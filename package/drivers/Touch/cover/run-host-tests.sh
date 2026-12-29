#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Synthetic inputs only. No device, system HID, network or kernel build needed.
set -eu
here=$(CDPATH='' cd "$(dirname "$0")" && pwd -P)
common="$here/../../../core/Common"
qcom="$here/../../../soc/Qcom"
geni="$qcom/geni"
out=$(mktemp -d "${TMPDIR:-/tmp}/dagu-cover.XXXXXXXX")
cleanup() {
    rm -f "$out/parse" "$out/stream" "$out/bus" "$out/se.o" "$out/i2c.o"
    rmdir "$out"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
cc=${CC:-clang}
cxx=${CXX:-clang++}
set -- -Wall -Wextra -Werror -I"$common" -I"$common/mmio" -I"$qcom"
"$cc" -std=c11 "$@" -ffreestanding -fsyntax-only "$here/test_nanosic803.c"
"$cxx" -std=c++17 "$@" -fno-exceptions -fno-rtti -ffreestanding -fsyntax-only \
    "$here/cover_stream_test.cpp" "$here/cover_bus_test.cpp"
set -- "$@" -O1 -fsanitize=address,undefined -fno-sanitize-recover=all
"$cc" -std=c11 "$@" -c "$geni/QcomGeniSe.c" -o "$out/se.o"
"$cc" -std=c11 "$@" -c "$geni/QcomGeniI2c.c" -o "$out/i2c.o"
if [ "$(uname -s)" = Darwin ]; then
    set -- "$@" -Wl,-adhoc_codesign
fi
"$cc" -std=c11 "$@" "$here/test_nanosic803.c" -o "$out/parse"
"$cxx" -std=c++17 "$@" -fno-exceptions -fno-rtti "$here/cover_stream_test.cpp" -o "$out/stream"
"$cxx" -std=c++17 "$@" -fno-exceptions -fno-rtti "$here/cover_bus_test.cpp" \
    "$geni/QcomGeniI2cBus.cpp" "$out/se.o" "$out/i2c.o" -o "$out/bus"
"$out/parse"
"$out/stream"
"$out/bus"
