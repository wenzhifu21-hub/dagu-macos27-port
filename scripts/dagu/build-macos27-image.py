#!/usr/bin/env python3
"""Audit macOS 26C5035r images and stage offline files for inspection.

--dry-run prints the plan. --gpt-head FILE inspects only an existing 4K
LUN 0 primary GPT backup and reports capacity without serials or partition IDs. Add --images DIR to verify OS.raw.dmg,
SystemOS.raw.dmg and App.raw.dmg against UniXNU's unmodified OS profile.
--stage-data --images DIR requires a macOS host and root to preserve owners.
It creates a private, fresh /private/tmp directory and leaves it for inspection.
The standalone Data.cdr is neither a packed RAM seed nor a dagu disk image.
--stage-system --images DIR [--data-stage DIR] uses ordinary files only.
It places the three original APFS containers and optionally a staged Data
container in a compact GPT test file inside a new host temporary directory.
Only the first container is checked by the dagu UFS GPT parser. The separate
containers do not implement the macOS SHNGROOT v2 contract. See macos27_root.py.
No repartitioning, OS/cryptex merge, physical disk selection or flash operation.
"""
import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zlib


REPO = Path(__file__).resolve().parents[2]
PROFILE = "macos-27.3-26C5035r"
TEMPLATE = "System/Library/Templates/Data"
HDI = "/usr/bin/hdiutil"
DISKUTIL = "/usr/sbin/diskutil"
SPEC = importlib.util.spec_from_file_location("dagu_disk", Path(__file__).with_name("build-single-apfs-image.py"))
disk = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(disk)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def plan():
    profile = REPO.parent / "UniXNU/profiles/os" / PROFILE / "profile.toml"
    mac = tomllib.loads(profile.read_text(encoding="utf-8"))
    board = tomllib.loads((REPO / "board.toml").read_text(encoding="utf-8"))
    payload = board["os_overrides"][PROFILE]["payload"]
    runtime = payload["runtime"]
    require(mac["ipsw"]["build"] == runtime["build"] == "26C5035r", "wrong OS build")
    require(payload["adt"]["root_match_volume_uuid"] == mac["root"]["os_volume_uuid"],
            "dagu root-matching differs from the macOS OS volume")
    inputs = {}
    for name in ("OS", "SystemOS", "App"):
        prefix = name.lower()
        sha = mac["root"][prefix + "_image_sha256"]
        volume = str(uuid.UUID(mac["root"][prefix + "_volume_uuid"])).upper()
        require(re.fullmatch("[0-9a-f]{64}", sha), f"invalid {name} image pin")
        inputs[name] = {"filename": name + ".raw.dmg", "sha256": sha, "volume_uuid": volume}
    require(len({row["volume_uuid"] for row in inputs.values()}) == 3, "duplicate source UUID")
    size = runtime["data_gib"]
    require(type(size) is int and 3 <= size < 47, "invalid staging Data size")
    return {
        "profile": PROFILE, "inputs": inputs, "inputs_verified": False, "data_staged": False,
        "system_staged": False,
        "data_gib": size, "template": "/" + TEMPLATE, "mount": "/System/Volumes/Data",
        "dagu_inner_gpt": disk.layout_geometry(disk.DUID_DISK_BLOCKS_4K),
        "deployable": False,
        "blockers": [
            "Data.cdr is separate. The boot payload requires its matching packed Data seed.",
            "The compact GPT test discards whole-disk signatures. Use macos27_root.py for verified windows.",
            "The compact GPT experiment is for host inspection only. Never write it to a device.",
        ],
    }


def valid_superblock(block):
    # APFS object checksum, as used by UniXNU/scripts/make-macos-data-seed.py.
    lo = hi = 0
    for (word,) in struct.iter_unpack("<I", block[8:]):
        lo = (lo + word) % 0xffffffff
        hi = (hi + lo) % 0xffffffff
    first = 0xffffffff - ((lo + hi) % 0xffffffff)
    second = 0xffffffff - ((lo + first) % 0xffffffff)
    return block[:8] == struct.pack("<II", first, second)


def host_path(path):
    """Reject device namespaces and links before opening any supplied path."""
    path = path.absolute()
    if os.name == "nt":
        require(re.fullmatch(r"[A-Za-z]:", path.drive) and not any(
            ":" in part or getattr(os.path, "isreserved", lambda p: Path(p).is_reserved())(part)
            for part in path.parts[1:]),
                "expected a local Windows host path")
    else:
        require(path.parts[1:2] not in (("dev",), ("sys",), ("proc",)), "device path forbidden")
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_reparse_tag", 0),
            f"{path}: refuse symbolic link or reparse point")
    resolved = path.resolve(strict=True)
    if os.name != "nt":
        require(resolved.parts[1:2] not in (("dev",), ("sys",), ("proc",)), "device path forbidden")
    else:
        require(re.fullmatch(r"[A-Za-z]:", resolved.drive), "require a local host path")
    return info


@contextmanager
def regular_input(path):
    info = host_path(path)
    require(stat.S_ISREG(info.st_mode), f"{path}: require a regular file")
    def opener(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with open(path, "rb", opener=opener) as stream:
        require(os.path.samestat(info, os.fstat(stream.fileno())), f"{path}: file changed while opening")
        yield stream


def check_raw(path, expected, *, copy_to=None):
    """Hash the raw disk and locate a checksummed APFS volume of the pinned UUID."""
    with regular_input(path) as stream:
        size = os.fstat(stream.fileno()).st_size
        require(8192 <= size <= disk.DUID_DISK_BLOCKS_4K * 4096 and size % 512 == 0,
                f"{path}: invalid sector count for the dagu disk")
        stream.seek(32)
        offset, end = 0, size
        if stream.read(4) != b"NXSB":
            partitions = [p for p in disk.parse_gpt(stream)["parts"] if p["type"] == disk.APFS_TYPE_GUID]
            require(len(partitions) == 1, f"{path}: require one APFS partition")
            offset = partitions[0]["first_lba"] * 512
            end = (partitions[0]["last_lba"] + 1) * 512
        nx = disk.nx_superblock_from(stream, offset)
        require(nx["block_size"] == 4096 and 0 < nx["block_count"] <= (end - offset) // 4096
                and end <= size, f"{path}: invalid APFS extent")
        stream.seek(offset)
        require(valid_superblock(stream.read(4096)), f"{path}: invalid APFS container checksum")
        stream.seek(0)
        digest = hashlib.sha256()
        container = hashlib.sha256()
        container_end = offset + nx["block_count"] * 4096
        position = 0
        while chunk := stream.read(8 << 20):
            digest.update(chunk)
            lo = max(offset, position)
            hi = min(container_end, position + len(chunk))
            if lo < hi:
                container.update(memoryview(chunk)[lo-position:hi-position])
            position += len(chunk)
            if copy_to is not None:
                copy_to.write(chunk)
        require(position == size, f"{path}: size changed during verification")
        require(digest.hexdigest() == expected["sha256"], f"{path}: raw SHA-256 mismatch")
        wanted = uuid.UUID(expected["volume_uuid"]).bytes
        stream.seek(offset)
        left = nx["block_count"] * 4096
        while left:
            chunk = stream.read(min(left, 8 << 20))
            require(chunk and len(chunk) % 4096 == 0, f"{path}: truncated APFS extent")
            left -= len(chunk)
            pos = chunk.find(b"APSB")
            while pos >= 0:
                if pos % 4096 == 32 and chunk[pos+208:pos+224] == wanted and valid_superblock(chunk[pos-32:pos+4064]):
                    return {"bytes": size, "container_uuid": nx["uuid"],
                            "container_offset": offset, "container_bytes": container_end - offset,
                            "container_sha256": container.hexdigest()}
                pos = chunk.find(b"APSB", pos + 4)
    raise ValueError(f"{path}: pinned volume UUID absent from valid APFS superblocks")


def check_inputs(report, directory, work=None):
    require(stat.S_ISDIR(host_path(directory).st_mode), "require a host image directory")
    for name, row in report["inputs"].items():
        source = directory / row["filename"]
        if work is not None and name == "OS":
            # Mount only a verified copy in the private host directory.
            with (work / "OS.raw.dmg").open("xb") as dest:
                info = check_raw(source, row, copy_to=dest)
        else:
            info = check_raw(source, row)
        row.update(info)
    report["inputs_verified"] = True


def staged_data(directory, report):
    """Local Data provenance is checked independently of Apple's three pinned disks."""
    require(stat.S_ISDIR(host_path(directory).st_mode), "require a Data staging directory")
    with regular_input(directory / "staging.json") as stream:
        raw = stream.read(1 << 20)
        require(len(raw) < 1 << 20, "oversized staging report")
        previous = json.loads(raw)
    require(previous["profile"] == PROFILE and previous["data_staged"] is True
            and previous["inputs_verified"] is True and previous["deployable"] is False
            and previous["data_gib"] == report["data_gib"], "unexpected Data staging report")
    for name, row in report["inputs"].items():
        for key in ("sha256", "volume_uuid"):
            require(row[key] == previous["inputs"][name][key], f"Data source differs for {name}")
    source = directory / "Data.cdr"
    row = {"volume_uuid": str(uuid.UUID(previous["data_uuid"])).upper(),
           "sha256": previous["data_sha256"]}
    row.update(check_raw(source, row))
    require(row["container_bytes"] == report["data_gib"] << 30, "unexpected staged Data size")
    return source, row


def system_layout(sources):
    """Use the dagu inner GPT helpers. The first APFS extent begins at LBA 40."""
    require(tuple(sources) in (("OS", "SystemOS", "App"), ("OS", "SystemOS", "App", "Data")),
            "unexpected APFS partition order")
    cursor = disk.APFS_PART_FIRST_LBA
    ids = set()
    parts = []
    for name, (_, row) in sources.items():
        for key in ("container_uuid", "volume_uuid"):
            identity = uuid.UUID(row[key])
            require(identity.int and identity not in ids, f"{name}: duplicate or missing APFS identity")
            ids.add(identity)
        length = row["container_bytes"]
        require(0 < length <= row["bytes"] - row["container_offset"] and length % 4096 == 0,
                f"{name}: invalid container length")
        end = cursor + length // 512
        parts.append({"name": name, "first_lba": cursor, "last_lba": end - 1,
                      "uuid": str(uuid.uuid4()).upper(), "volume_uuid": row["volume_uuid"],
                      "container_uuid": row["container_uuid"], "bytes": length,
                      "sha256": row["container_sha256"]})
        cursor = end
    # Reserve 33 sectors for backup entries/header and round to a complete 4 KiB block.
    geometry = disk.layout_geometry((cursor + 33 + 7) // 8)
    require(geometry["disk_blocks_4k"] <= disk.DUID_DISK_BLOCKS_4K
            and geometry["part_last_lba"] == cursor - 1, "compact GPT exceeds dagu disk bounds")
    return {"disk_uuid": str(uuid.uuid4()).upper(), "disk_bytes": geometry["disk_bytes"],
            "sector_bytes": 512, "partitions": parts, "data_included": "Data" in sources,
            "readback_verified": False}


def gpt_edges(layout):
    total = layout["disk_bytes"] // 512
    entries = bytearray(128 * 128)
    for i, part in enumerate(layout["partitions"]):
        entry = disk.gpt_entries(part["first_lba"], part["last_lba"], uuid.UUID(part["uuid"]), part["name"])
        entries[128*i:128*(i+1)] = entry[:128]
    crc = zlib.crc32(entries)
    guid = uuid.UUID(layout["disk_uuid"])
    first = disk.gpt_header(1, total - 1, 40, total - 34, 2, crc, guid)
    last = disk.gpt_header(total - 1, 1, 40, total - 34, total - 33, crc, guid)
    head = disk.protective_mbr(total) + first + entries + bytes(6 * 512)
    tail = bytes(7 * 512) + entries + last
    return head, tail


def transfer(stream, length, *, dest=None, whole=None):
    digest = hashlib.sha256()
    while length:
        chunk = stream.read(min(8 << 20, length))
        require(chunk, "truncated APFS extent")
        digest.update(chunk)
        if dest is not None:
            dest.write(chunk)
        if whole is not None:
            whole.update(chunk)
        length -= len(chunk)
    return digest.hexdigest()


def verify_system(image, layout):
    """Read back both GPT copies, alignment padding, and every APFS byte."""
    head, tail = gpt_edges(layout)
    with regular_input(image) as stream:
        require(os.fstat(stream.fileno()).st_size == layout["disk_bytes"], "wrong file size")
        gpt = disk.parse_gpt(stream)
        require(len(gpt["parts"]) == len(layout["partitions"]), "wrong partition count")
        stream.seek(0)
        require(stream.read(len(head)) == head, "primary GPT or padding differs")
        whole = hashlib.sha256(head)
        for part, actual in zip(layout["partitions"], gpt["parts"]):
            require(actual["type"] == disk.APFS_TYPE_GUID and
                    all(actual[k] == part[k] for k in ("name", "first_lba", "last_lba", "uuid"))
                    and stream.tell() == part["first_lba"] * 512 and stream.tell() % 4096 == 0
                    and (part["last_lba"] - part["first_lba"] + 1) * 512 == part["bytes"],
                    "unexpected GPT partition")
            require(transfer(stream, part["bytes"], whole=whole) == part["sha256"],
                    f"{part['name']}: APFS readback mismatch")
        require(stream.read(len(tail)) == tail and not stream.read(1), "backup GPT or padding differs")
        whole.update(tail)
    return whole.hexdigest()


def stage_system(report, directory, data_stage):
    check_inputs(report, directory)
    sources = {name: (directory / row["filename"], row) for name, row in report["inputs"].items()}
    if data_stage is not None:
        sources["Data"] = staged_data(data_stage, report)
    layout = system_layout(sources)
    root = Path(tempfile.gettempdir()).resolve(strict=True)
    require(stat.S_ISDIR(host_path(root).st_mode), "unexpected temporary directory")
    require(shutil.disk_usage(root).free >= layout["disk_bytes"] + (1 << 20), "insufficient temporary space")
    work = Path(tempfile.mkdtemp(prefix="dagu-gpt-inspection-", dir=root))
    print(f"Host inspection only. Never flash. Private directory: {work}", file=sys.stderr)
    image = work / "multi-apfs.gpt-test"
    head, tail = gpt_edges(layout)
    with image.open("xb") as dest:
        dest.write(head)
        for part in layout["partitions"]:
            source, row = sources[part["name"]]
            with regular_input(source) as stream:
                stream.seek(row["container_offset"])
                require(transfer(stream, part["bytes"], dest=dest) == part["sha256"],
                        f"{source}: container changed after verification")
        dest.write(tail)
    layout["sha256"] = verify_system(image, layout)
    layout["readback_verified"] = True
    report.update(system_staged=True, system_image=str(image), system_layout=layout)
    with (work / "inspection.json").open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)


def plist(*args):
    return plistlib.loads(subprocess.check_output(args))


def check_owner(image, device):
    require(re.fullmatch(r"/dev/disk[0-9]+", device), "unexpected virtual disk identifier")
    owners = [row["image-path"] for row in plist(HDI, "info", "-plist")["images"]
              if any(e.get("dev-entry") == device for e in row.get("system-entities", []))]
    require(len(owners) == 1 and Path(owners[0]).resolve() == image,
            f"cannot establish attachment ownership for {image}")


@contextmanager
def mounted(image, point, *, readonly):
    """Only attach files in this invocation's private directory."""
    require(image.parent == point.parent and stat.S_ISREG(image.lstat().st_mode), "unexpected image path")
    require(readonly or image.name == "Data.cdr", "only the fresh Data image may be writable")
    point.mkdir(mode=0o700)
    flags = ["-readonly"] if readonly else []
    if image.name == "OS.raw.dmg":
        flags.extend(["-imagekey", "diskimage-class=CRawDiskImage"])
    attached = plist(HDI, "attach", "-nobrowse", "-owners", "on", "-mountpoint", point,
                     "-plist", *flags, image)
    entities = attached["system-entities"]
    device = entities[0]["dev-entry"]
    try:
        check_owner(image, device)
        volumes = [e for e in entities if e.get("mount-point")]
        require(len(volumes) == 1 and Path(volumes[0]["mount-point"]) == point and point.is_mount(),
                f"unexpected mount for {image}")
        info = plist(DISKUTIL, "info", "-plist", point)
        require("/dev/" + info["DeviceIdentifier"] == volumes[0]["dev-entry"]
                and Path(info["MountPoint"]) == point and info["FilesystemType"].lower() == "apfs",
                "mounted volume identity mismatch")
        mount_flags = os.statvfs(point).f_flag
        # MNT_RDONLY and MNT_IGNORE_OWNERSHIP, Darwin bsd/sys/mount.h.
        require(bool(mount_flags & 1) == readonly and not mount_flags & 0x00200000,
                "incorrect mount access or disabled ownership")
        yield str(uuid.UUID(info["VolumeUUID"])).upper(), info["VolumeName"]
    finally:
        check_owner(image, device)
        subprocess.run([HDI, "detach", device], check=True)


def check_system(point):
    files = ("sbin/launchd", "usr/share/firmlinks", "System/Library/CoreServices/SystemVersion.plist")
    directories = ("private", "System/Volumes/Data", TEMPLATE, TEMPLATE + "/private/var")
    for relative in files + directories:
        path = point / relative
        require(path.resolve(strict=True).is_relative_to(point), f"system path escapes OS: {relative}")
        if relative in files:
            require(path.is_file(), f"missing system file {relative}")
        else:
            require(path.is_dir() and not path.is_symlink(), f"invalid system directory {relative}")
    version = plistlib.loads((point / "System/Library/CoreServices/SystemVersion.plist").read_bytes())
    require(version.get("ProductBuildVersion") == "26C5035r", "wrong SystemVersion build")
    links = (point / "usr/share/firmlinks").read_bytes()
    require(0 < len(links) <= 16384 and b"/private\tprivate" in links.splitlines(),
            "missing mandatory /private firmlink")


def check_copy(source, target):
    """Walk without following symlinks and compare the persisted Data payload."""
    count = 0
    for entry in source.iterdir():
        other = target / entry.name
        a, b = entry.lstat(), other.lstat()
        require((a.st_mode, a.st_uid, a.st_gid) == (b.st_mode, b.st_uid, b.st_gid),
                f"{entry}: Data type/mode/owner mismatch")
        if stat.S_ISDIR(a.st_mode):
            count += check_copy(entry, other)
        elif stat.S_ISLNK(a.st_mode):
            require(os.readlink(entry) == os.readlink(other), f"{entry}: Data symlink differs")
        elif stat.S_ISREG(a.st_mode):
            with entry.open("rb") as src, other.open("rb") as dst:
                require(hashlib.file_digest(src, "sha256").digest() == hashlib.file_digest(dst, "sha256").digest(),
                        f"{entry}: Data content differs")
        else:
            raise ValueError(f"{entry}: unsupported Data template entry")
        count += 1
    return count


def stage(report, directory):
    require(sys.platform == "darwin" and os.geteuid() == 0, "Data staging needs macOS and root to preserve owners")
    needed = (directory / "OS.raw.dmg").lstat().st_size + (report["data_gib"] << 30)
    require(shutil.disk_usage("/private/tmp").free >= needed, "insufficient host space for OS copy and Data")
    work = Path(tempfile.mkdtemp(prefix="dagu-macos-data-", dir="/private/tmp"))
    print(f"Private staging directory (retained on failure): {work}", file=sys.stderr)
    check_inputs(report, directory, work)
    dest = work / "Data.cdr"
    system = work / "system"
    with mounted(work / "OS.raw.dmg", system, readonly=True) as (source_id, _):
        require(source_id == report["inputs"]["OS"]["volume_uuid"], "mounted OS UUID mismatch")
        check_system(system)
        subprocess.run([HDI, "create", "-size", f"{report['data_gib']}g", "-layout", "NONE",
                        "-fs", "APFS", "-volname", "Data", "-type", "UDTO", dest], check=True)
        with mounted(dest, work / "new", readonly=False) as (data_id, name):
            require(name == "Data" and data_id not in {item["volume_uuid"] for item in report["inputs"].values()},
                    "unexpected Data volume identity")
            subprocess.run(["/usr/bin/ditto", system / TEMPLATE, work / "new"], check=True)
        with mounted(dest, work / "readback", readonly=True) as identity:
            require(identity == (data_id, "Data"), "Data UUID changed after detach")
            checked = check_copy(system / TEMPLATE, work / "readback")
            require(checked > 0, "empty Data template")
    with dest.open("rb") as image:
        data_hash = hashlib.file_digest(image, "sha256").hexdigest()
    report.update(data_staged=True, data_image=str(dest), data_uuid=data_id, data_sha256=data_hash,
                  checked_entries=checked)
    with (work / "staging.json").open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)


def audit_outer_gpt(path):
    """Compare a saved 4K Android GPT to the UFS driver's 48 GiB reference layout."""
    with regular_input(path) as stream:
        require(os.fstat(stream.fileno()).st_size <= 4 << 20, "expected a GPT header backup")
        gpt = disk.parse_gpt(stream, sector_size=disk.BLOCK4K)
    parts = sorted(gpt["parts"], key=lambda part: part["first_lba"])
    next_lba = gpt["first_usable"]
    names, ids = {}, set()
    largest = 0
    for p in parts:
        name, first, last = p["name"], p["first_lba"], p["last_lba"]
        require(next_lba <= first <= last <= gpt["last_usable"], "overlapping or out-of-range partition")
        require(name and "\x00" not in name and "\ufffd" not in name and name not in names,
                "invalid or duplicate partition label")
        require(p["uuid"] not in ids and uuid.UUID(p["uuid"]).int, "duplicate or zero partition UUID")
        ids.add(p["uuid"])
        largest = max(largest, first - next_lba)
        names[name] = last + 1 - first
        next_lba = last + 1
    largest = max(largest, gpt["last_usable"] + 1 - next_lba)
    require("userdata" in names and "super" in names, "expected Android LUN 0")
    header = (REPO / "package/drivers/UfsDisk/include/UfsDiskAbi.h").read_text(encoding="utf-8")
    def blocks(key):
        match = re.search(r"^#define\s+UFSDISK_" + key + r"_BLOCKS_4K\s+([0-9]+)ULL\b", header, re.M)
        require(match, f"UfsDisk geometry missing: {key}")
        return int(match[1])
    expected = blocks("UNIXNU_TOTAL")
    require(blocks("DISK0") == disk.DUID_DISK_BLOCKS_4K and
            expected == blocks("DISK0") + blocks("LOGRESERVE"), "inconsistent UFS layout")
    return dict(primary_gpt_verified=True, secondary_gpt_verified=False,
                sector_bytes=disk.BLOCK4K, partitions=len(parts),
                userdata_bytes=names["userdata"] * disk.BLOCK4K,
                unixnu_bytes=names.get("unixnu", 0) * disk.BLOCK4K,
                reference_bytes=expected * disk.BLOCK4K,
                largest_gap_bytes=largest * disk.BLOCK4K,
                contiguous_gap_fits_reference=largest >= expected,
                device_access=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--stage-data", action="store_true")
    mode.add_argument("--stage-system", action="store_true")
    parser.add_argument("--gpt-head", type=Path, help="inspect a regular file with the 4K primary GPT")
    parser.add_argument("--images", type=Path)
    parser.add_argument("--data-stage", type=Path, help="directory with Data.cdr and its staging.json")
    args = parser.parse_args(argv)
    if not args.dry_run and not args.images:
        parser.error("staging needs --images DIR")
    if args.data_stage and not args.stage_system:
        parser.error("--data-stage requires --stage-system")
    report = plan()
    if args.gpt_head:
        if not args.dry_run:
            parser.error("--gpt-head requires --dry-run")
        report["android"] = audit_outer_gpt(args.gpt_head)
        if not report["android"]["unixnu_bytes"]:
            report["blockers"].append("Missing unixnu partition on LUN 0. Do not change the Android GPT.")
    if args.stage_data:
        stage(report, args.images)
    elif args.stage_system:
        stage_system(report, args.images, args.data_stage)
    elif args.images:
        check_inputs(report, args.images)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, IndexError, struct.error, plistlib.InvalidFileException,
            subprocess.CalledProcessError, disk.BuildError) as error:
        raise SystemExit(f"macOS staging failed: {error}")
