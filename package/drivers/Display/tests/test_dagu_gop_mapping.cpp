// SPDX-License-Identifier: BSD-2-Clause-Patent
// No IOKit dependencies or memory accesses through these synthetic addresses.
#include "types.h"
#include "DaguGopMapping.h"

#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)

int main()
{
    constexpr UINT64 pa = 0x98000000u;
    constexpr UINTPTR va = 0x70000000u;
    constexpr UINT64 w = 1600, h = 2560, stride = w * 4u, frame = h * stride;
    constexpr UINT64 high = (UINT64)1 << 32;
    DaguDisplayMode mode = {};
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, va, frame));
    CHECK(!dagu_gop_record_mode(nullptr, pa, w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, 0, w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa + 2, w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, UINT64_MAX - 3, w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, 0, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, 0, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, high + w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, high + h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, high + stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, stride - 4));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, stride + 1));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, stride + 2));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, DAGU_MAX_STRIDE + 4));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, stride, 4, frame + 4));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, stride, 0, frame - 1));
    CHECK(!mode.valid);

    CHECK(dagu_gop_record_mode(&mode, pa, w, h, stride));
    CHECK(dagu_gop_record_mode(&mode, pa, w, h, stride, 0, frame));
    CHECK(dagu_gop_record_mode(&mode, pa, w, h, stride, 0, frame + 4096));
    CHECK(dagu_gop_record_mode(&mode, pa, w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa + 4, w, h, stride));
    CHECK(!dagu_gop_record_mode(&mode, pa, h, w, h * 4));
    CHECK(!dagu_gop_record_mode(&mode, pa, w, h, stride + 4));
    CHECK(mode.valid && mode.bootPhysical == pa && mode.width == w && mode.height == h);
    CHECK(mode.allocSize == 16384000u && mode.bootStride == 6400u && mode.panelSplitX == 800u);

    CHECK(dagu_gop_mapping_matches(mode, w, h, pa, va, frame));
    CHECK(dagu_gop_mapping_matches(mode, w, h, pa, va + 4, frame));
    CHECK(!dagu_gop_mapping_matches(mode, h, w, pa, va, frame));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa + 4, va, frame));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, 0, frame));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, va + 1, frame));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, UINTPTR_MAX - 3, frame));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, va, frame - 1));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, va, frame + 1));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, va, frame + 4 * h));
    CHECK(!dagu_gop_mapping_matches(mode, w, h, pa, va, frame + high * h));
    CHECK(dagu_gop_mapping_matches(mode, w, h, pa, va, frame));

    const UINT64 padded[] = {6404, 10240};
    for (UINT64 pitch : padded) {
        DaguDisplayMode other = {};
        CHECK(dagu_gop_record_mode(&other, pa, w, h, pitch));
        CHECK(other.allocSize == pitch * h && other.panelSplitX == 800u);
        CHECK(dagu_gop_mapping_matches(other, w, h, pa, va, pitch * h));
        CHECK(!dagu_gop_mapping_matches(other, w, h, pa, va, frame));
    }
    return 0;
}
