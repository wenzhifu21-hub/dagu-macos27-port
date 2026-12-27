#!/usr/bin/env python3
"""Prepare a clean, isolated Ath12kWifi source tree for dagu's QCA6390 adapters.

Run --fetch then --check *before* build-dagu-ath11k-wifi.py. The builder modifies
the checkout in place. Use a new workspace for each build. No firmware, XNU
kernel or binary driver is downloaded here. The default action is offline.

This is a compatibility candidate, separate from UniXNU's WCN7850 component.
The newer aa9a1b02 nw_mainline.c requires AWDL sources absent from dagu's list.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile


DEVICE = Path(__file__).resolve().parents[2]
ADAPTER = DEVICE / "package/drivers/Wifi/ath11k"
DEFAULT = DEVICE / "build/dagu-wifi/Ath12kWifi"
UPSTREAM = "https://github.com/UniXNU/Ath12kWifi.git"
REVISION = "61c3fac122ccfdc54c4adc70eae93c545918928c"
LOCK = "f23882695f1c136c27b3f9cb36673bebad9ae1fc2af3fa787a98bd4add76c3c9"
FETCHER = "702f762644de45a773dc5607c75ac9b044ca2c2915adf13b5f7694ccd015d7ac"
ATH = "drivers/net/wireless/ath/ath11k"
TREE_PATHS = {
    "ath11k": ATH, "mhi": "drivers/bus/mhi/host", "qmi": "drivers/soc/qcom",
    "mac80211": "net/mac80211", "cfg80211": "net/wireless",
}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def checked_bytes(path, digest):
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, f"{path}: SHA-256 mismatch")
    return data


def git(directory, *args, offline=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    if offline:
        env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    return subprocess.check_output(["git", "-C", directory, *args], text=True, env=env).strip()


def checkout(path, url, revision, fetch, sparse=False):
    """Fetch an exact commit, even for FreeBSD's moving releng/15.1 branch."""
    if fetch and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            repo = Path(tmp) / "src"
            git(tmp, "init", "-q", str(repo))
            git(repo, "config", "core.autocrlf", "false")
            git(repo, "remote", "add", "origin", url)
            # Set up partial-clone lazy loading before sparse checkout. The upstream
            # fetcher adds its locked paths after both dependency SHAs are verified.
            if sparse:
                git(repo, "config", "remote.origin.promisor", "true")
                git(repo, "config", "remote.origin.partialclonefilter", "blob:none")
                git(repo, "sparse-checkout", "init", "--cone")
            filters = ["--filter=blob:none"] if sparse else []
            git(repo, "fetch", "--depth=1", "--no-tags", *filters, "origin", revision)
            git(repo, "checkout", "-q", "--detach", revision)
            repo.rename(path)
    require(not path.is_symlink() and (path / ".git").is_dir(), f"missing checkout: {path}")
    head = git(path, "rev-parse", "HEAD", offline=True)
    require(head == revision, f"{path}: expected {revision}, got {head}. Use a fresh workspace.")
    require(git(path, "remote", "get-url", "origin", offline=True) == url, f"{path}: unexpected origin")
    changes = git(path, "diff", "--name-only", "HEAD", "--", offline=True).splitlines()
    # The pinned fetcher excludes case-folded netfilter headers on macOS.
    if sparse and path.name == "linux":
        changes = [s for s in changes if not s.startswith("include/uapi/linux/netfilter")]
    require(not changes, f"{path}: modified {changes[:4]}. Use a fresh workspace before overlay.")


def entries(contents):
    return [line.strip() for line in contents.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def check_manifest(upstream, local):
    """The adapter replaces just the ath12k transport and its two board files."""
    require(len(local) == len(set(local)) == 110, "expected 110 distinct dagu source entries")
    common = {s for s in upstream if not s.startswith("ath12k:")} - {"src/nw_wifi.c", "src/nw_debug.c"}
    local_common = {s for s in local if not s.startswith("ath11k:")} - {
        "src/nw_wifi_ath11k.c", "src/nw_debug_ath11k.c"}
    require(common == local_common, f"unmatched Wi-Fi sources: {sorted(common ^ local_common)}")


def check_anchors(read):
    """Preflight the source substitutions made by build-dagu-ath11k-wifi.py."""
    for name, needle in (
        ("shim/include/lx_pci.h", "#include <linux/bitmap.h>"),
        ("src/nw_cfg80211_control.h", "int nw_cfg80211_set_power(int enabled);"),
        ("src/nw_mainline.c", "    if (!result) result = nw_cfg80211_event_send(&b);\n"),
        ("deps/linux/drivers/bus/mhi/host/boot.c", "\tret = request_firmware(&firmware, fw_name, dev);"),
        (f"deps/linux/{ATH}/dp_rx.c", "\t\tif (rate_mcs > ATH11K_VHT_MCS_MAX) {"),
        (f"deps/linux/{ATH}/pci.c", "static int ath11k_pci_init(void)"),
        (f"deps/linux/{ATH}/pci.c", "static void ath11k_pci_exit(void)"),
        (f"deps/linux/{ATH}/mac.c", '#include "mac.h"\n'),
        (f"deps/linux/{ATH}/mac.c", "\tSET_IEEE80211_PERM_ADDR(ar->hw, ar->mac_addr);"),
        (f"deps/linux/{ATH}/mac.c", "static void ath11k_mac_op_flush("),
    ):
        require(read(name).count(needle) == 1, f"{name}: missing or ambiguous anchor {needle!r}")
    fn = re.search(r"^int ath11k_wmi_cmd_send\(.*?^\}", read(f"deps/linux/{ATH}/wmi.c"),
                   re.MULTILINE | re.DOTALL)
    require(fn and "wait_event_timeout(" in fn[0], "wmi.c: incompatible ath11k_wmi_cmd_send")
    require("nw_awdl_bridge_" not in read("src/nw_mainline.c"), "unsupported AWDL dependencies")
    require("extern struct nw_wifi_stats nw_wifi_stats;" in read("include/nw_abi.h"),
            "nw_wifi_stats must be data")


def verify_sources(work, lock):
    for tree in ("linux", "freebsd"):
        for name in lock[tree]["required"]:
            require((work / "deps" / tree / name).is_file(), f"missing {tree}/{name}")
    wpa = lock["supplicant"]
    archive = work / "deps" / wpa["archive"]
    checked_bytes(archive, wpa["sha256"])
    unpacked = work / "deps" / wpa["directory"]
    with tarfile.open(archive) as tar:
        for name in wpa["required"]:
            member = tar.extractfile(f"{wpa['directory']}/{name}")
            require(member and member.read() == (unpacked / name).read_bytes(), f"changed {name}")

    def read(name):
        return (work / name).read_text(encoding="utf-8")

    local = entries((ADAPTER / "sources-ath11k.txt").read_text(encoding="utf-8"))
    check_manifest(entries(read("tools/sources.txt")), local)
    check_anchors(read)
    for item in local:
        tree, sep, name = item.partition(":")
        if not sep:
            src = ADAPTER / Path(item).name if item.endswith("_ath11k.c") else work / item
        elif tree == "generated":
            continue  # prepare-cfg80211-{native,events}.py create these later.
        elif tree == "crypto":
            src = unpacked / "src/crypto" / name
        else:
            src = work / "deps/linux" / TREE_PATHS[tree] / name
        require(src.is_file(), f"missing input for {item}: {src}")


def prepare(work, fetch):
    checkout(work, UPSTREAM, REVISION, fetch)
    lock = json.loads(checked_bytes(work / "tools/source-lock.json", LOCK))
    helper = work / "tools/fetch-sources.py"
    checked_bytes(helper, FETCHER)
    require(not (work / "deps").is_symlink(), "unexpected deps symlink")
    for name in ("linux", "freebsd"):
        dep = lock[name]
        checkout(work / "deps" / name, dep["url"], dep["commit"], fetch, sparse=True)
    if fetch:
        # The verified upstream helper populates sparse paths and checks the
        # supplicant tarball hash before unpacking. No adapter overlay is applied.
        subprocess.run([sys.executable, "-I", helper], cwd=work, check=True)
    verify_sources(work, lock)
    print(f"dagu ath11k source preflight passed: {REVISION}, Linux {lock['linux']['ref']}, "
          f"FreeBSD {lock['freebsd']['commit']}, {lock['supplicant']['directory']}")
    print("Source checks only. The archive, firmware and macOS network service still need validation.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=DEFAULT)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--fetch", action="store_true", help="download missing locked sources")
    action.add_argument("--check", action="store_true", help="offline source preflight (default)")
    args = parser.parse_args()
    try:
        prepare(args.workspace.absolute(), args.fetch)
    except (OSError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        raise SystemExit(f"ath11k source preflight: {exc}") from exc


if __name__ == "__main__":
    main()
