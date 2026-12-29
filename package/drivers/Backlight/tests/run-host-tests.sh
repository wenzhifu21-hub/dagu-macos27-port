#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause-Patent
set -eu

here=$(cd "$(dirname "$0")" && pwd -P)
driver=$(cd "$here/.." && pwd -P)
pkg=$(cd "$driver/../.." && pwd -P)
common="$pkg/core/Common"
out=$(mktemp -d "${TMPDIR:-/tmp}/dagu-bl.XXXXXXXX")
trap 'rm -f "$out/legacy" "$out/mac"; rmdir "$out"' EXIT
set -- -std=c++20 -fno-exceptions -fno-rtti -O1 -Wall -Wextra -Werror \
    -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer \
    -I"$here/stubs" -I"$driver" -I"$pkg" -I"$common" -I"$common/mmio"
if [ "$(uname -s)" = Darwin ]; then
    set -- "$@" -isysroot "$(xcrun --show-sdk-path)" -Wl,-adhoc_codesign
fi
"${CXX:-clang++}" "$@" "$here/backlight_host_test.cpp" -o "$out/legacy"
"$out/legacy"
"${CXX:-clang++}" "$@" -DDAGU_MACOS27_BACKLIGHT=1 "$here/backlight_host_test.cpp" -o "$out/mac"
"$out/mac"
