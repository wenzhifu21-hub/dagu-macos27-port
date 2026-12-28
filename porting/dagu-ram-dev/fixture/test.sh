#!/usr/bin/env bash
set -euo pipefail
if [[ $# -ne 2 ]]; then
  echo "usage: bash $0 <public-source-root> <work-output-dir>" >&2
  exit 2
fi
src=$(cd -- "$1" && pwd -P)
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p -- "$2"
out=$(cd -- "$2" && pwd -P)
stage=$(mktemp -d "$out/ram-host.XXXXXX")
test -d "$stage"
mkdir -p "$stage/source/driver" "$stage/source/lib" "$stage/mock/Protocol" "$stage/mock/Library"
cp -- "$here/host_fixture.c" "$stage/"
cp -- "$here/mock/HostMock.h" "$stage/mock/"
for name in DebugLib.h UefiBootServicesTableLib.h MemoryAllocationLib.h SortLib.h; do
  cp -- "$here/mock/Library/$name" "$stage/mock/Library/"
done
copy_verified() {
  local rel="$1" dest="$2" hash="$3"
  printf '%s  %s\n' "$hash" "$src/$rel" | sha256sum -c -
  cp -- "$src/$rel" "$stage/$dest"
  printf '%s  %s\n' "$hash" "$stage/$dest" | sha256sum -c -
}
{
  echo "Public source revision: dbfb86c09ec253a61535ea4096abe8b4f164b510"
  copy_verified "Silicon/Silicium/SiliciumPkg/Drivers/RamManagerDxe/RamManager.c" "source/driver/RamManager.c" f21045e2ca73208d3dc55a1bcadae71bcf55cd2c60baafd68d6664a51398e527
  copy_verified "Silicon/Qualcomm/QcomPkg/Library/RamManagerLib/RamManager.c" "source/lib/RamManager.c" a857d76eb2e34dd0b7ebace3dd01bc63d3ccaaf4a3e3feb7d903a13fd3cce12f
  copy_verified "Silicon/Qualcomm/QcomPkg/Include/Protocol/EFIRamPartition.h" "mock/Protocol/EFIRamPartition.h" b2a65a39131c51f8867335fc8131a4a3c4ed6dcae96e808108bc670f6cfb3dae
  copy_verified "Silicon/Silicium/SiliciumPkg/Include/Library/EfiMemoryMapUtilsLib.h" "mock/Library/EfiMemoryMapUtilsLib.h" 9b6f4e6c9d6ac71b06cad5a5340d3683313e66cc5a17b13476a0cab230e40332
  copy_verified "Silicon/Silicium/SiliciumPkg/Include/Library/MemoryAllocationHelperLib.h" "mock/Library/MemoryAllocationHelperLib.h" 29f03a733a4df4b707a879e70dea70adb1a8dfac405df369dc9c9032df6813ed
  copy_verified "Silicon/Silicium/SiliciumPkg/Include/Library/RamManagerLib.h" "mock/Library/RamManagerLib.h" 8e89787c6a8ea7823131ab44bd38fe0493041ab470adb9cb318c6862fb0f5b1e
  cd "$stage"
  compiler="${CC:-cc}"
  "$compiler" --version
  "$compiler" -std=c11 -O2 -Wall -Wextra -I mock host_fixture.c source/lib/RamManager.c -o ram_fixture
  for mode in exhaustive integration mapfail protocolfail; do
    ./ram_fixture "$mode"
  done
  echo "Host fixture completed: no real memory, device or EFI operations."
} 2>&1 | tee "$stage/test.log"
echo "Output: $stage"
