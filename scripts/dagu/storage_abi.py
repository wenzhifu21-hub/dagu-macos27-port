"""Select the IOStorageFamily class layout for the kernel's userspace target."""
import os
from pathlib import Path
import shutil
import subprocess


def storage_target(arguments: list[str]) -> str:
    """Check the target before selecting either ABI or source files."""
    target = os.environ.get("UNIXNU_XNU_TARGET")
    if target is not None and target not in ("ios", "macosx"):
        raise SystemExit(f"Unsupported storage target: {target!r}")
    for name, platform in (("OSX", "macosx"), ("IOS", "ios")):
        flag = f"-DXNU_TARGET_OS_{name}"
        if flag in arguments or f"{flag}=1" in arguments:
            if target is not None and target != platform:
                raise SystemExit(f"IOStorageFamily: {flag} conflicts with target {target}")
            target = platform

    return target or "ios"


def target_flags(out: Path, arguments: list[str]) -> list[str]:
    """Use one ABI for IOBlockStorageDevice, its UFS subclass and NativeRamBlock."""
    if storage_target(arguments) == "macosx":
        # Like UniXNU's build-sheng-source-storage.py, keep the iOS target triple.
        # IOStorageFamily alone needs the four TARGET_OS_OSX virtual methods.
        header = out / "macos-target.h"
        header.write_text("#include <TargetConditionals.h>\n"
                          "#undef TARGET_OS_OSX\n#define TARGET_OS_OSX 1\n", encoding="ascii")
        return ["-include", str(header)]

    # The iPadOS 17 SDK layout excludes those methods. Keep its header before
    # build/storage-abi/include, which may contain the host SDK's copy.
    include = out / "include-ios"
    include.mkdir(parents=True, exist_ok=True)
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    shutil.copyfile(Path(sdk) / "usr/include/TargetConditionals.h", include / "TargetConditionals.h")
    return ["-I", str(include)]
