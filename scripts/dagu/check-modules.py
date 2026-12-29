#!/usr/bin/env python3
"""Host-side gate for the dagu board wiring and the scripts that produce it.

`scripts/unixnu/kernel.py` validates the archives it builds, but three things it cannot see
are exactly the three things that break a boot most quietly:

  1. **`CONFIG_XNU_EXTRA_LD_ARCHIVES`.** kernel.py's archive preflight only inspects keys that
     end in `_ARCHIVE` (singular) whose value ends in `.a`. The board's
     force-load list is `_ARCHIVES` (plural) holding `-Wl,-force_load,<path>` words inside
     one quoted string, so every path in it is unvalidated: a stale row means `ld` fails late
     (or, worse for a weak-imported module, the feature silently never appears). This script
     checks every path exists, and that no two force-loaded archives define the same strong
     symbol -- `force_load` pulls *every* member in, so a duplicate is a link error at best.
  2. **`board.toml` -> `scripts/dagu/`.** The archives list names board scripts by relative
     path (`dagu/dagu-usb.py`). A rename in one file and not the other only shows up as
     "build script missing" after a full prepare. Here it is a one-second check, plus a syntax
     compile of every board script with the stdlib compiler (in memory: no `__pycache__` in
     the repo).
  3. **The official framework checkout.** `../UniXNU/` must stay clean: the four iron rules in
     AGENTS.md put every device change in this repo. Untracked files are tolerated (feeds and
     build scratch land there), and `drivers/DarwinBoot` is a known local variant; anything
     else that is tracked and modified is a violation. Opt-in with `--check-unixnu-clean`
     because it reports on a *different* repository than the one being checked.

Nothing here builds anything or touches the network. It is safe to run on every commit and it
is step 2 of `scripts/check-device.sh`.

    python3 scripts/dagu/check-modules.py --device .
    python3 scripts/dagu/check-modules.py --device . --tree out/dagu/<profile>/dagu/tree
    python3 scripts/dagu/check-modules.py --defconfig configs/dagu_macos_defconfig \
        --archives-dir out/dagu/macos-27.3-26C5035r/dagu_macos/tree/build/dagu
    python3 scripts/dagu/check-modules.py --device . --check-unixnu-clean
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

SCRIPT_DIR = Path(__file__).resolve().parent          # <device>/scripts/dagu
DEVICE_DEFAULT = SCRIPT_DIR.parent.parent             # <device>

# The one tracked file the official checkout is allowed to carry as a local variant. AGENTS.md
# §0 still forbids *new* changes; this exception predates the gate and lives in the tree the
# board builder expects (`drivers/DarwinBoot` is the fork's own driver directory).
UNIXNU_ALLOWED = {"drivers/DarwinBoot"}

FORCE_LOAD_PREFIX = "-Wl,-force_load,"
ARCHIVES_KEY = "CONFIG_XNU_EXTRA_LD_ARCHIVES"
UFS_KEY = "CONFIG_XNU_NATIVE_UFS_ARCHIVE"
DISPLAY_KEY = "CONFIG_XNU_NATIVE_LEGACY_DISPLAY"
SWPAC_KEY = "CONFIG_XNU_SW_PAC"
DISPLAY_ARCHIVE = "{tree}/build/native-legacy-display/libNativeLegacyDisplay.late.a"

# Stage A supplies these in MacProviders. Stage B must restore the real owners.
DISPLAY_PROVIDERS = {
    "Display": ("native_legacy_panel_off", "native_legacy_formats", "native_legacy_direct_snapshot"),
    "Touch": ("dagu_hid_button_send", "dagu_touch_probe"),
    "Sensors": ("dagu_sensors_handle_command", "dagu_sensors_probe"),
}


class Module(NamedTuple):
    archive: str
    exports: tuple[str, ...]


class Failure(RuntimeError):
    """A check failed. The message is printed verbatim under the section that raised it."""


# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------

def section(title: str) -> None:
    print(f"\n== {title}")


def ok(message: str) -> None:
    print(f"   ok   {message}")


def note(message: str) -> None:
    print(f"   --   {message}")


def fail(message: str) -> None:
    print(f"   FAIL {message}")


def load_gate(device: Path):
    """Import scripts/dagu/macho_gate.py from the device checkout being checked.

    The import happens after `--device` is resolved (not at module import), so the gate that
    runs is the one belonging to the tree under test rather than to whichever checkout this
    script was copied from.
    """
    gate_dir = device / "scripts" / "dagu"
    if not (gate_dir / "macho_gate.py").is_file():
        raise Failure(f"{gate_dir}/macho_gate.py is missing; the device checkout is incomplete")
    if str(gate_dir) not in sys.path:
        sys.path.insert(0, str(gate_dir))
    # A device gate must not leave build droppings in the device repo: importing the module
    # would otherwise drop scripts/dagu/__pycache__/ next to the source.
    sys.dont_write_bytecode = True
    import macho_gate  # noqa: PLC0415 - deliberate late import, see docstring

    return macho_gate


def read_board(device: Path):
    """board.toml as a dict. tomllib is stdlib from 3.11; the fallback is an explicit error."""
    board_path = device / "board.toml"
    if not board_path.is_file():
        raise Failure(f"{board_path} is missing; --device does not look like a board repo")
    try:
        import tomllib
    except ModuleNotFoundError as error:  # pragma: no cover - 3.11+ is a repo requirement
        raise Failure("python3 is older than 3.11, so tomllib is unavailable; "
                      "install/point at 3.11+ (see AGENTS.md)") from error
    with board_path.open("rb") as handle:
        return tomllib.load(handle)


def select_profile(device: Path, requested: Path | None) -> tuple[dict, Path]:
    """Resolve the board override like unixnu/profiles.py: merge, then remove dotted keys."""
    board = read_board(device)
    overrides = board.pop("os_overrides", {})
    name = board["kernel"]["defconfig"]
    path = requested or Path(name)
    if not path.is_absolute():
        path = device / ("configs" if path.parent == Path(".") else "") / path
    if not path.is_file():
        raise Failure(f"{path} is missing")
    profiles = {board["board"]["os_profile"]: name}
    for profile, override in overrides.items():
        if "defconfig" in override.get("kernel", {}):
            profiles[profile] = override["kernel"]["defconfig"]
    matched = [profile for profile, cfg in profiles.items() if cfg == path.name]
    if len(matched) != 1:
        raise Failure(f"{path.name} does not select exactly one board.toml profile")
    profile = matched[0]
    overlay = overrides.get(profile, {})
    removed = overlay.pop("remove", [])

    def merge(base, changes):
        for key, value in changes.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                merge(base[key], value)
            else:
                base[key] = value

    merge(board, overlay)
    for dotted in removed:
        *parents, leaf = dotted.split(".")
        node = board
        for key in parents:
            node = node.get(key, {})
        node.pop(leaf, None)
    board["board"]["os_profile"] = profile
    return board, path


def read_config(path: Path) -> dict[str, str]:
    config = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = raw.strip().partition("=")
        if not sep or key not in {ARCHIVES_KEY, UFS_KEY, DISPLAY_KEY, SWPAC_KEY, "CONFIG_XNU_NATIVE_UFS"}:
            continue
        if key in config:
            raise Failure(f"{path}: duplicate {key}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        config[key] = value
    return config


def find_tree(device: Path, profile: str, config: Path, args) -> Path | None:
    """Only inspect the selected profile. Both explicit path options require real outputs."""
    if args.archives_dir is not None:
        directory = args.archives_dir.resolve()
        if not directory.is_dir() or directory.parts[-2:] != ("build", "dagu"):
            raise Failure(f"--archives-dir {directory} must be an existing <tree>/build/dagu")
        return directory.parent.parent
    if args.tree is not None:
        tree = args.tree.resolve()
        if not tree.is_dir():
            raise Failure(f"--tree {tree} is not a directory")
        return tree
    variant = config.name.removesuffix("_defconfig")
    tree = device / "out" / "dagu" / profile / variant / "tree"
    if (tree / "build/dagu").is_dir():
        return tree.resolve()
    return None


# --------------------------------------------------------------------------------------
# check a: board.toml -> scripts/dagu
# --------------------------------------------------------------------------------------

def board_script_rows(board: dict) -> list[tuple[str, str]]:
    """(label, script path) for every `dagu/*.py` the board configuration names.

    Both places that can name a board script are read: `[kernel].archives` (the ordered build
    list) and `[kernel.embedded_components]` (the components that are built as a side effect
    of another archive, e.g. GopFramebuffer -> dagu-gop-display.py).
    """
    rows = []
    kernel = board.get("kernel", {})
    for index, entry in enumerate(kernel.get("archives", [])):
        rows.append((f"archives[{index}]", entry))
    for name, entry in (kernel.get("embedded_components") or {}).items():
        rows.append((f"embedded_components.{name}", entry))
    selected = []
    for label, entry in rows:
        parts = str(entry).split()
        if not parts:
            continue
        script = parts[0]
        if script.startswith("dagu/") and script.endswith(".py"):
            selected.append((label, script))
    return selected


def check_board_scripts(device: Path, board: dict) -> list[str]:
    """Check a: every board script referenced by board.toml exists in scripts/dagu/."""
    referenced = board_script_rows(board)
    script_dir = device / "scripts" / "dagu"
    missing = []
    for label, script in referenced:
        path = device / "scripts" / script
        if not path.is_file():
            missing.append(f"{label} names scripts/{script}, which does not exist")
    if missing:
        raise Failure("board.toml names scripts that do not exist:\n      "
                      + "\n      ".join(missing))
    ok(f"board.toml references {len(referenced)} dagu script(s), all present")

    # The inverse drift is not an error (a script can be a helper only), but it is worth
    # naming: it is how a rename leaves a dead file behind.
    named = {device / "scripts" / script for _, script in referenced}
    unused = sorted(path.name for path in script_dir.glob("*.py")
                    if path not in named and path.name != Path(__file__).name)
    if unused:
        note(f"{len(unused)} script(s) under scripts/dagu/ are not named by board.toml "
             f"(helpers or stale): {', '.join(unused[:8])}"
             + (" ..." if len(unused) > 8 else ""))
    return [str(device / "scripts" / script) for _, script in referenced]


# --------------------------------------------------------------------------------------
# check b: every board script compiles
# --------------------------------------------------------------------------------------

def check_script_syntax(device: Path) -> int:
    """Check b: compile every scripts/dagu/**/*.py in memory (never writes __pycache__).

    Recursive on purpose: the hand-run userland/GPU builders live in scripts/dagu/userland/,
    and tests/ carries the host-side suites; a rename that breaks their syntax must fail here
    even though board.toml never names them.
    """
    script_dir = device / "scripts" / "dagu"
    scripts = sorted(path for path in script_dir.rglob("*.py") if "__pycache__" not in path.parts)
    if not scripts:
        raise Failure(f"no python scripts under {script_dir}")
    broken = []
    for path in scripts:
        try:
            compile(path.read_bytes(), str(path), "exec")
        except SyntaxError as error:
            broken.append(f"{path.name}:{error.lineno}: {error.msg}")
        except (ValueError, OSError) as error:  # NUL bytes, undecodable file, ...
            broken.append(f"{path.name}: {error}")
    if broken:
        raise Failure("scripts/dagu contains files that do not compile:\n      "
                      + "\n      ".join(broken))
    ok(f"{len(scripts)} script(s) under scripts/dagu/ compile (no __pycache__ written)")
    return len(scripts)


# --------------------------------------------------------------------------------------
# check c: force-loaded archives exist and do not collide
# --------------------------------------------------------------------------------------

def module_output(device: Path, relative: str) -> Module:
    """Mirror module.mk's default archive and the literal overrides used by this board."""
    name = Path(relative).name
    recipe = device / "package" / relative / "build.mk"
    text = recipe.read_text(encoding="utf-8").replace("\\\n", " ")
    archive = re.search(r"^ARCHIVE\s*:=\s*(\S+)", text, re.M)
    output = archive[1] if archive else f"$(OUT_DIR)/lib{name.removeprefix('_')}.a"
    output = output.replace("$(OUT_DIR)", "{tree}/build/dagu").replace("$(TREE)", "{tree}")
    exports = re.search(r"^EXPORTS\s*:=\s*([^#\n]+)", text, re.M)
    required = tuple(exports[1].split()) if exports else ()
    # The custom builders have no EXPORTS variable. Check their C entry points too.
    required += {
        "UfsDisk": ("native_source_storage_start", "native_ufs_single_disk_root_authorized"),
        "Video": ("dagu_video_module_init", "dagu_video_handle_command"),
        "Wifi": ("dagu_wifi_phase_a_init", "dagu_wifi_handle_command"),
    }.get(name, ())
    return Module(output, required)


def archive_plan(board: dict, config: dict[str, str], modules: dict[str, Module]) -> dict[str, Module]:
    """Cross-check make targets, force_load, UFS and GopFramebuffer, even without Xcode."""
    selected = modules.copy()
    macos = board["board"]["os_profile"].startswith("macos-")
    if SWPAC_KEY in config or "SwPac" in selected:
        raise Failure("retired authentication compatibility module in the build")
    if macos:
        if "MacProviders" not in selected or not selected["MacProviders"].exports:
            raise Failure("macOS requires the MacProviders link-time bridge")
        gpu = selected["Adreno650"]
        selected["Adreno650"] = Module(gpu.archive, gpu.exports + ("sheng_sched_has_active_gpu_render",))
        ufs = selected["UfsDisk"]
        selected["UfsDisk"] = Module(ufs.archive, ufs.exports + (
            "native_verified_block_manifest_sha384", "native_verified_block_volume_device",
            "native_verified_block_root_authorized", "vr_open", "vr_verify_block", "verified_root_key"))
    else:
        selected.pop("MacProviders", None)
    if config.get("CONFIG_XNU_NATIVE_UFS") != "y":
        raise Failure("dagu requires CONFIG_XNU_NATIVE_UFS=y")
    if "UfsDisk" not in selected or config.get(UFS_KEY) != selected["UfsDisk"].archive:
        raise Failure(f"{UFS_KEY} must match the UfsDisk archive in dagu.mk")

    if config.get(DISPLAY_KEY) not in ("y", "n"):
        raise Failure(f"{DISPLAY_KEY} must be explicitly set to y or n")
    display = config[DISPLAY_KEY] == "y"
    kernel = board["kernel"]
    for group in (board["components"]["include"], kernel.get("embedded_components", {})):
        if ("GopFramebuffer" in group) != display:
            raise Failure(f"GopFramebuffer selection disagrees with {DISPLAY_KEY}")
    gop = "dagu/dagu-gop-display.py --with-presenter"
    if kernel["archives"].count(gop) != int(display) or (
        display and kernel["embedded_components"]["GopFramebuffer"] != gop
    ):
        raise Failure(f"GopFramebuffer recipe disagrees with {DISPLAY_KEY}")
    if display:
        if "Display" not in selected or selected["Display"].archive != DISPLAY_ARCHIVE:
            raise Failure(f"Display must build {DISPLAY_ARCHIVE}")
        for name, symbols in DISPLAY_PROVIDERS.items():
            if name not in selected:
                raise Failure(f"{name} missing from dagu.mk with Display enabled")
            module = selected[name]
            selected[name] = Module(module.archive, tuple(dict.fromkeys(module.exports + symbols)))
    else:
        if not macos:
            raise Failure("the display-free bootstrap only applies to macOS")
        for name in DISPLAY_PROVIDERS:
            selected.pop(name, None)
        bridge = selected["MacProviders"]
        stubs = tuple(symbol for names in DISPLAY_PROVIDERS.values() for symbol in names)
        selected["MacProviders"] = Module(bridge.archive, bridge.exports + stubs)

    commands = [row.split()[1:] for row in kernel["archives"] if row.startswith("dagu/dagu-make.py ")]
    if len(commands) != 1:
        raise Failure("expected exactly one dagu/dagu-make.py command in kernel.archives")
    targets = set(commands[0]) - {"patches"}
    if targets == {"all"}:
        targets = set(modules)
    if not selected.keys() <= targets or targets - modules.keys():
        raise Failure(f"dagu-make.py target mismatch: missing {sorted(selected.keys() - targets)}, "
                      f"unknown {sorted(targets - modules.keys())}")
    if not display and targets.intersection(DISPLAY_PROVIDERS):
        raise Failure("display-free bootstrap must omit Display, Touch and Sensors make targets")

    words = config.get(ARCHIVES_KEY, "").split()
    if not words or not all(word.startswith(FORCE_LOAD_PREFIX) for word in words):
        raise Failure(f"{ARCHIVES_KEY} must contain {FORCE_LOAD_PREFIX}<archive> entries")
    paths = [word.removeprefix(FORCE_LOAD_PREFIX) for word in words]
    if len(set(paths)) != len(paths):
        raise Failure(f"{ARCHIVES_KEY} contains duplicate archives")
    expected = {module.archive for name, module in selected.items() if name not in {"Display", "UfsDisk"}}
    if set(paths) != expected:
        raise Failure(f"{ARCHIVES_KEY} differs from selected modules: missing {sorted(expected - set(paths))}, "
                      f"unexpected {sorted(set(paths) - expected)}")
    if len({entry.archive for entry in selected.values()}) != len(selected):
        raise Failure("multiple dagu modules produce the same archive")
    ok(f"{len(selected)} selected board modules, {len(paths)} force-load entries, "
       f"UfsDisk, Display {'enabled' if display else 'disabled (bootstrap)'}")
    return selected


def check_archives(device: Path, tree: Path, plan: dict[str, Module]) -> None:
    """Explicit archive checks are mandatory, including UFS and the sibling Display output."""
    paths = {name: Path(info.archive.replace("{tree}", str(tree))) for name, info in plan.items()}
    missing = [str(path) for path in paths.values() if not path.is_file() or not path.stat().st_size]
    if missing:
        raise Failure(f"{len(missing)}/{len(paths)} missing or empty board archive(s):\n      "
                      + "\n      ".join(missing))
    gate = load_gate(device)
    owners: dict[str, list[str]] = {}
    for name, archive in paths.items():
        try:
            if not gate.archive_members(archive):
                raise Failure(f"{archive}: no archive members")
            gate.assert_required_symbols(archive, list(plan[name].exports))
            symbols = gate.strong_defined_symbols(archive)
        except (gate.GateError, OSError) as error:
            raise Failure(f"{archive}: {error}") from error
        if not symbols:
            raise Failure(f"{archive}: no strong external definitions")
        required = DISPLAY_PROVIDERS.get(name, ())
        if name == "MacProviders":
            required = plan[name].exports
        if any("swpac" in symbol.lower() for symbol in symbols):
            raise Failure(f"{archive}: retired compatibility symbol")
        for provider in required:
            if provider not in symbols and f"_{provider}" not in symbols:
                raise Failure(f"{archive}: missing strong provider {provider}")
        for symbol in symbols:
            owners.setdefault(symbol, []).append(archive.name)
    duplicates = {symbol: names for symbol, names in owners.items() if len(names) > 1}
    if duplicates:
        detail = [f"{symbol}: {', '.join(names)}"
                  for symbol, names in sorted(duplicates.items())[:12]]
        raise Failure(f"{len(duplicates)} duplicate strong definition(s):\n      " + "\n      ".join(detail))
    ok(f"{len(paths)} nonempty board archives under {tree}, required exports present")
    ok(f"{len(owners)} strong symbol(s), no duplicate definitions")


# --------------------------------------------------------------------------------------
# check d: the official checkout is clean
# --------------------------------------------------------------------------------------

def check_unixnu_clean(device: Path) -> None:
    """Check d: no tracked file in ../UniXNU/ is modified (untracked scratch is ignored)."""
    framework = (device.parent / "UniXNU").resolve()
    if not (framework / ".git").exists():
        note(f"{framework} is not a git checkout; skipped")
        return
    result = subprocess.run(["git", "-C", str(framework), "status", "--porcelain"],
                            capture_output=True, text=True)
    if result.returncode:
        raise Failure(f"git status failed in {framework}: "
                      + (result.stderr or result.stdout).strip()[-1500:])

    violations, untracked, allowed = [], 0, []
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:].strip()
        if path in UNIXNU_ALLOWED:
            allowed.append(path)
            continue
        if code == "??":
            untracked += 1
            continue
        violations.append(f"{code} {path}")
    if violations:
        raise Failure(
            f"{len(violations)} tracked file(s) in the official checkout {framework} are "
            "modified (AGENTS.md §0 forbids any change there):\n      "
            + "\n      ".join(violations[:12])
            + ("\n      ..." if len(violations) > 12 else ""))
    ok(f"official checkout {framework.name}/ has no tracked modifications "
       f"({untracked} untracked item(s) ignored"
       + (f", allowed: {', '.join(sorted(allowed))}" if allowed else "") + ")")


# --------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------

def check_dagu_mk(device: Path, board: dict) -> dict[str, Module]:
    """Check dagu.mk explicit includes, package/<layer>/<Mod>/build.mk coverage, embedded_components.

    `package/` is a two-level tree: the only directories directly under it are the three layer
    directories (`core`, `soc`, `drivers`) plus `_NO_USE`; every directory under a layer is a
    module and must carry a build.mk that dagu.mk includes exactly once.
    """
    layers = ("core", "soc", "drivers")
    mk = device / "scripts" / "dagu" / "dagu.mk"
    if not mk.is_file():
        raise Failure(f"{mk} is missing")
    prefix = "include $(DEVICE)/package/"
    included: list[str] = []
    for raw in mk.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith(prefix) and line.endswith("/build.mk"):
            parts = line.removeprefix(prefix).removesuffix("/build.mk").split("/")
            if len(parts) != 2 or parts[0] not in layers:
                raise Failure(f"{mk}: `{line}` is not package/<layer>/<Mod>/build.mk "
                              f"(layer must be one of {', '.join(layers)})")
            included.append(f"{parts[0]}/{parts[1]}")
    if not included:
        raise Failure(f"{mk} has no `include $(DEVICE)/package/<layer>/<Mod>/build.mk` lines")
    dups = [m for m in included if included.count(m) > 1]
    if dups:
        raise Failure(f"{mk} includes module(s) more than once: {', '.join(sorted(set(dups)))}")
    missing_mk = [m for m in included if not (device / "package" / m / "build.mk").is_file()]
    if missing_mk:
        raise Failure(f"dagu.mk includes missing build.mk for: {', '.join(missing_mk)}")

    # `_NO_USE` is the archive for retired implementations (e.g. the legacy NativeUfs driver);
    # it has no build.mk and must not count as a module directory.
    top_dirs = sorted(p.name for p in (device / "package").iterdir()
                      if p.is_dir() and not p.name.startswith("."))
    stray = [d for d in top_dirs if d not in (*layers, "_NO_USE")]
    if stray:
        raise Failure(f"package/ has dir(s) outside {', '.join((*layers, '_NO_USE'))}: "
                      f"{', '.join(stray)}")
    pkg_dirs: list[str] = []
    for layer in layers:
        layer_dir = device / "package" / layer
        if not layer_dir.is_dir():
            raise Failure(f"package/{layer}/ is missing; package/ is a core/soc/drivers tree")
        pkg_dirs += sorted(f"{layer}/{p.name}" for p in layer_dir.iterdir()
                           if p.is_dir() and not p.name.startswith("."))
    no_mk = [d for d in pkg_dirs if not (device / "package" / d / "build.mk").is_file()]
    if no_mk:
        raise Failure(f"package/<layer>/<Mod>/ dir(s) without build.mk: {', '.join(no_mk)}")
    disabled = [d for d in pkg_dirs if d not in included]
    ok(f"dagu.mk explicitly includes {len(included)}/{len(pkg_dirs)} "
       f"package/<layer>/<Mod>/build.mk module(s)")
    if disabled:
        note(f"disabled (commented out) in dagu.mk: {', '.join(disabled)}")

    archives = board.get("kernel", {}).get("archives", [])
    embedded = board.get("kernel", {}).get("embedded_components", {})
    for comp, row in embedded.items():
        hits = sum(1 for item in archives if item == row)
        if hits != 1:
            raise Failure(f"[kernel.embedded_components].{comp} = {row!r} matched {hits} row(s) in [kernel].archives (expected 1)")
    ok(f"[kernel.embedded_components]: {len(embedded)} value(s), one archive row each")

    patch = device / "patches" / "scripts" / "dagu-ufs-archive-path.patch"
    if not patch.is_file():
        raise Failure(f"{UFS_KEY} needs {patch}")
    ok(f"{UFS_KEY} wired with {patch.relative_to(device)}")
    modules = {Path(m).name: module_output(device, m) for m in included}
    if len(modules) != len(included):
        raise Failure("dagu.mk declares the same module name in multiple package layers")
    return modules


def run(args) -> int:
    device = args.device.resolve() if args.device else DEVICE_DEFAULT
    if not (device / "board.toml").is_file():
        raise Failure(f"{device}/board.toml not found; pass --device <board repo>")
    print(f"check-modules: device {device}")

    board, defconfig = select_profile(device, args.defconfig)
    profile = board["board"]["os_profile"]
    print(f"check-modules: {defconfig.name} -> {profile}")
    section("a. board.toml -> scripts/dagu")
    check_board_scripts(device, board)

    section("b. dagu.mk & package/*/build.mk")
    modules = check_dagu_mk(device, board)

    section("c. board script syntax")
    check_script_syntax(device)

    section("d. selected board archives")
    plan = archive_plan(board, read_config(defconfig), modules)
    tree = find_tree(device, profile, defconfig, args)
    if tree is None:
        note("static checks only, archive files not verified. "
             "Pass --archives-dir <tree>/build/dagu to require all outputs")
    else:
        check_archives(device, tree, plan)

    section("e. official framework checkout")
    if args.check_unixnu_clean:
        check_unixnu_clean(device)
    else:
        note("skipped (pass --check-unixnu-clean to verify ../UniXNU/ has no tracked edits)")

    print("\ncheck-modules: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate the dagu board wiring: board.toml script references, board "
                    "script syntax, the defconfig force-load list, and the official "
                    "framework checkout.")
    parser.add_argument("--device", type=Path,
                        help="device repository root (default: this script's repo, "
                             "i.e. the parent of scripts/)")
    parser.add_argument("--defconfig", type=Path,
                        help="board defconfig relative to --device, or an absolute path "
                             "(default: configs/dagu_defconfig)")
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument("--tree", type=Path,
                         help="require all archives under this build tree (default: detect "
                              "out/dagu/<os_profile>/<defconfig variant>/tree/build/dagu)")
    outputs.add_argument("--archives-dir", type=Path,
                         help="require all archives in <tree>/build/dagu and the sibling "
                              "native-legacy-display directory when Display is enabled")
    parser.add_argument("--check-unixnu-clean", action="store_true",
                        help="also verify ../UniXNU/ has no tracked modifications")
    try:
        return run(parser.parse_args(argv))
    except (Failure, OSError, ValueError, KeyError) as error:
        fail(str(error))
        print("\ncheck-modules: FAIL")
        return 1


if __name__ == "__main__":
    sys.exit(main())
