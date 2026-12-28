#!/usr/bin/env bash
# Independent public compile-only development checks. No linked firmware or device output.
set -euo pipefail
BOARD="$(cd "${1:?public source root}" && pwd)"
MU="$(cd "${2:?public header root}" && pwd)"
WORK="${3:?new scratch directory}"
EXPORT="$(cd "${4:?evidence export directory}" && pwd)"
HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
test ! -e "$WORK"
mkdir -p "$WORK"
CL="$EXPORT/compile-results.txt"
SY="$EXPORT/synthetic-results.txt"
test ! -e "$CL" && test ! -e "$SY"
printf '%s\n' 'Public standard source-only AArch64 translation-unit compile; no link, no firmware, no execution.' > "$CL"
clang-18 --version >> "$CL" 2>&1
llvm-readobj-18 --version >> "$CL" 2>&1
printf 'UTC_START %s\n' "$(date -u +%FT%TZ)" >> "$CL"
ARGS=(--target=aarch64-pc-windows-msvc -ffreestanding -fshort-wchar -fno-builtin -fno-stack-protector
      -Wall -Wextra -Werror=implicit-function-declaration -Werror=incompatible-pointer-types -Werror=int-conversion
      -include Uefi.h -I "$MU/MdePkg/Include" -I "$MU/MdePkg/Include/AArch64" -I "$MU/MdeModulePkg/Include"
      -I "$BOARD/Silicon/Silicium/SiliciumPkg/Include" -I "$BOARD/Silicon/Qualcomm/QcomPkg/Include")
sources=(Silicon/Silicium/SiliciumPkg/Drivers/RamManagerDxe/RamManager.c
         Silicon/Qualcomm/QcomPkg/Library/RamManagerLib/RamManager.c)
compile=PASS
for i in 0 1; do
  rel="${sources[$i]}"
  obj="$WORK/module-$i.obj"
  printf 'COMPILE %s\n' "$rel" >> "$CL"
  sha256sum "$BOARD/$rel" >> "$CL"
  if clang-18 "${ARGS[@]}" -c "$BOARD/$rel" -o "$obj" >> "$CL" 2>&1; then
    if llvm-readobj-18 --file-headers "$obj" > "$WORK/module-$i-header.txt" 2>&1 && grep -Eq "Machine:.*ARM64" "$WORK/module-$i-header.txt" && grep -Eq "OptionalHeaderSize:[[:space:]]*0([[:space:]]|$)" "$WORK/module-$i-header.txt"; then
      cat "$WORK/module-$i-header.txt" >> "$CL"
      printf 'COMPILE_EXIT=0 OBJECT_HEADER_INSPECTED %s\n' "$rel" >> "$CL"
    else
      rc=$?; cat "$WORK/module-$i-header.txt" >> "$CL"; printf 'OBJECT_HEADER_EXIT=%s %s\n' "$rc" "$rel" >> "$CL"; compile=FAIL
    fi
  else
    rc=$?; printf 'COMPILE_EXIT=%s %s\n' "$rc" "$rel" >> "$CL"; compile=FAIL
  fi
done
printf 'UTC_END %s\nCOMPILE_STATUS=%s\n' "$(date -u +%FT%TZ)" "$compile" >> "$CL"
printf '%s\n' 'SYNTHETIC ONLY: fictional host page intervals, stub APIs and recorders; no real device access or physical memory mapping.' > "$SY"
cc --version >> "$SY" 2>&1
printf 'UTC_START %s\n' "$(date -u +%FT%TZ)" >> "$SY"
if bash "$HERE/fixture/test.sh" "$BOARD" "$WORK/host-fixture" >> "$SY" 2>&1; then
  synth=PASS; printf '%s\n' 'SYNTHETIC_EXIT=0' >> "$SY"
else
  rc=$?; synth=FAIL; printf 'SYNTHETIC_EXIT=%s\n' "$rc" >> "$SY"
fi
printf 'UTC_END %s\nSYNTHETIC_STATUS=%s\n' "$(date -u +%FT%TZ)" "$synth" >> "$SY"
printf '{"board_module_compile":"%s","synthetic_checks":"%s"}\n' "$compile" "$synth" > "$WORK/status.json"
# Object and host fixture binaries remain isolated and are never packaged or uploaded.
