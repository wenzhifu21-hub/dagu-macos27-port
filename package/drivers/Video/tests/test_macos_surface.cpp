// SPDX-License-Identifier: BSD-2-Clause-Patent
// No memory descriptor, hardware, or protected content is used.
#include "types.h"
#define DAGU_VIDEO_HOST_TEST 1
#include "DaguMacSurface.h"
#include <stdio.h>
#include <stdlib.h>

using namespace dagu_video;
namespace {
unsigned checks = 0;
#define CHECK(x) do { ++checks; if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); exit(1); } } while (0)
struct Plane {
    UINT64 width, height, bpr, offset, length;
    UINT8 compression;
};
struct Sample {
    UINT32 id = 41, format = kPixelFmt420v, count = 2;
    bool tiled = false, protectedContent = false;
    UINT64 allocation = 3110400, offset = 0;
    Plane planes[2] = {{1920,1080,1920,0,2073600,0},{960,540,1920,2073600,1036800,0}};
};
const Sample &get(const VOID *s)
{
    CHECK(s);
    return *static_cast<const Sample *>(s);
}
const Plane &plane(const VOID *s, UINT32 i)
{
    const auto &p = get(s);
    CHECK(i < 2 && (i < p.count || (!p.count && !i)));
    return p.planes[i];
}
void expect(Sample s, bool yes, UINT32 available = 3112960)
{
    MappedSurface out = {};
    out.size = available;
    out.surface_id = 41;
    CHECK((MacSurfaceGeometry(&s, &out) == kSurfaceOk) == yes);
    if (!yes) {
        CHECK(out.size == available && !out.width && !out.height && !out.plane_count && !out.pixel_format);
        return;
    }
    CHECK(out.size == s.allocation && out.surface_id == s.id && out.plane_count == s.count);
    CHECK(out.width == s.planes[0].width && out.height == s.planes[0].height && out.pixel_format == s.format);
    for (UINT32 i = 0; i < (s.count ? s.count : 1u); ++i) {
        const auto &a = out.planes[i];
        const auto &b = s.planes[i];
        CHECK(a.width == b.width && a.height == b.height && a.bytes_per_row == b.bpr &&
              a.offset == b.offset && a.alloc_size == b.length);
    }
}
} // namespace

namespace dagu_video {
extern "C" {
UINT32 dagu_video_surface_id(const VOID *p) { return get(p).id; }
UINT32 dagu_video_surface_format(const VOID *p) { return get(p).format; }
UINT32 dagu_video_surface_count(const VOID *p) { return get(p).count; }
UINT64 dagu_video_surface_offset(const VOID *p, UINT32 i) { return plane(p,i).offset; }
UINT64 dagu_video_surface_plane_size(const VOID *p, UINT32 i) { return plane(p,i).length; }
UINT64 dagu_video_surface_width(const VOID *p, UINT32 i) { return plane(p,i).width; }
UINT64 dagu_video_surface_height(const VOID *p, UINT32 i) { return plane(p,i).height; }
UINT64 dagu_video_surface_bpr(const VOID *p, UINT32 i) { return plane(p,i).bpr; }
UINT64 dagu_video_surface_allocation(const VOID *p) { return get(p).allocation; }
UINT64 dagu_video_surface_alloc_offset(const VOID *p) { return get(p).offset; }
const VOID *dagu_video_surface_protection(const VOID *p) { return get(p).protectedContent ? p : nullptr; }
UINT8 dagu_video_surface_compression(const VOID *p, UINT32 i) { return plane(p,i).compression; }
bool dagu_video_surface_tiled(VOID *p) { return get(p).tiled; }
}
}

int main()
{
    Sample s;
    CHECK(!MacSurfaceMappable(nullptr));
    CHECK(MacSurfaceGeometry(&s, nullptr) == kSurfaceErrGeometry);
    expect(s, true);
    expect(s, true, 3110400);
    expect(s, false, 3110399);
    s.format = kPixelFmt420f;
    expect(s, true);
    s.format = kPixelFmtX420;
    expect(s, false);
    s = {};
    s.id = 123;
    expect(s, false);
    s = {};
    s.tiled = true;
    expect(s, false);
    s = {};
    s.protectedContent = true;
    expect(s, false);
    s = {};
    s.offset = 1;
    expect(s, false);
    s = {};
    s.count = 3;
    expect(s, false);
    for (UINT32 i = 0; i < 2u; ++i) {
        for (UINT32 x = 1; x <= 255; ++x) {
            s = {};
            s.planes[i].compression = static_cast<UINT8>(x);
            expect(s, false);
        }
        UINT64 Plane::*fields[] = {&Plane::width, &Plane::height, &Plane::bpr,
                                   &Plane::offset, &Plane::length};
        for (auto field : fields) {
            s = {};
            s.planes[i].*field = ~0ULL;
            expect(s, false);
            s = {};
            s.planes[i].*field = 1ULL << 32;
            expect(s, false);
        }
    }
    s = {};
    s.planes[1].offset--;
    expect(s, false);
    s = {};
    s.planes[1].length--;
    expect(s, false);
    s = {};
    s.planes[1].bpr--;
    expect(s, false);
    s = {};
    s.planes[0].width--;
    expect(s, false);
    s = {};
    s.format = 0;
    s.count = 0;
    s.allocation = 8192;
    s.planes[0] = {0,0,0,0,8192,0};
    expect(s, true);
    s.planes[0].length--;
    expect(s, false);
    s.planes[0] = {8192,1,8192,0,8192,0};
    expect(s, true);
    s.planes[0] = {128,64,128,0,8192,0};
    expect(s, false);
    s.format = kPixelFmtL008;
    expect(s, true);
    s.count = 1;
    expect(s, true);
    // Every aligned pitch from HD up to UHD, with a full guard page between planes.
    for (UINT32 w = 1280; w <= 3840; w += 2) {
        const UINT32 pitch = (w + 127u) & ~127u;
        const UINT32 y = pitch * 1080u, uv = pitch * 540u;
        s = {};
        s.planes[0] = {w,1080,pitch,0,y,0};
        s.planes[1] = {w/2,540,pitch,y+4096u,uv,0};
        s.allocation = y + 4096u + uv;
        expect(s, true, static_cast<UINT32>(s.allocation));
        expect(s, false, static_cast<UINT32>(s.allocation)-1u);
    }
    printf("PASS macOS IOSurface metadata: %u checks\n", checks);
    return 0;
}
