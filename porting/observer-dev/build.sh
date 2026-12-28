#!/usr/bin/env bash
# Build only an ordinary EFI application. No device images or real-device access.
# Public EDK2 pin fbe0805b2091393406952e84724188f8c1941837
# EDK2_INCLUDE=/absolute/path/to/edk2/MdePkg/Include
set -euo pipefail
P="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
OUT="$(mkdir -p -- "${1:?Usage: bash build.sh <new-output-dir>}" && cd -- "$1" && pwd)"
CLANG="${CLANG:-clang-18}"
LLD="${LLD:-lld-link-18}"
CC="${HOST_CC:-cc}"
PYTHON="${PYTHON:-python3}"
"$CC" -std=c11 -pedantic -O2 -Wall -Wextra -Werror "$P/test_page_plan.c" -o "$OUT/test-page-plan"
"$OUT/test-page-plan" | tee "$OUT/test-results.txt"
"$PYTHON" -B "$P/test_paged_capture.py" | tee -a "$OUT/test-results.txt"
if [[ "${MAPOBS_HOST_ONLY:-0}" == 1 ]]; then
    printf '%s\n' 'HOST-ONLY: standard EFI compilation and real VM execution not performed' | tee -a "$OUT/test-results.txt"
    exit 0
fi
: "${EDK2_INCLUDE:?Set EDK2_INCLUDE to the public EDK2 MdePkg/Include directory}"
test -f "$EDK2_INCLUDE/Uefi.h"
test -f "$EDK2_INCLUDE/AArch64/ProcessorBind.h"
"$CLANG" --version | tee -a "$OUT/test-results.txt"
"$LLD" --version | tee -a "$OUT/test-results.txt"
"$CLANG" --target=aarch64-pc-windows-msvc -ffreestanding -fshort-wchar -fno-stack-protector -fno-builtin -Os -Wall -Wextra -Werror \
  -I"$EDK2_INCLUDE" -I"$EDK2_INCLUDE/AArch64" -I"$P" -c "$P/map_observer_paged.c" -o "$OUT/MapObserver.obj"
"$LLD" /subsystem:efi_application /entry:efi_main /nodefaultlib /machine:arm64 \
  /out:"$OUT/MapObserver.efi" "$OUT/MapObserver.obj"
sha256sum "$P/map_observer_paged.c" "$P/mapobs_page_plan.h" "$OUT/MapObserver.efi" | tee -a "$OUT/test-results.txt"
printf '%s\n' 'PASS EFI compile/link only; no device or OS boot claim' | tee -a "$OUT/test-results.txt"
