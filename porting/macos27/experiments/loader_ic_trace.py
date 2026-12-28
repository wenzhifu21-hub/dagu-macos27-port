"""Opt-in third, pre-MMU loader marker; preserves the prior overlay and all handoff instructions."""
import loader_handoff_trace as base

PRIOR_SHA = "06cc9d5316e6a9e6bc630a0acb84766aabd2e28d24c5497d256b86359416e2f9"
NEW_SHA = "245cf27008908873874a951509ba56bed4212f83c1828f2663c10d5274d9cd74"
ANCHOR = b'  ic iallu\n  dsb sy\n  isb\n  mrs x4, sctlr_el1\n'
REPLACEMENT = b'  ic iallu\n  dsb sy\n  isb\n  // Cyan: original instruction-cache invalidate and its barriers returned.\n  // Do not touch framebuffer after the original SCTLR_EL1 transition.\n  // x8 is the tested amber slot (width-156); the cyan slot is 72px to its right.\n  cbz x8, 20f\n  add x11, x8, #288\n  mov w12, #0xFFFF\n  movk w12, #0xFF00, lsl #16\n  mov x10, #24\n17:\n  mov x13, #96\n18:\n  subs x13, x13, #4\n  str w12, [x11, x13]\n  b.ne 18b\n  dsb sy\n  bic x14, x11, x7\n  add x15, x11, #96\n19:\n  dc civac, x14\n  add x14, x14, x6\n  cmp x14, x15\n  b.lo 19b\n  add x11, x11, x9\n  subs x10, x10, #1\n  b.ne 17b\n  dsb sy\n20:\n  mrs x4, sctlr_el1\n'

def overlay(data):
    previous = base.overlay(data)
    lf = base.canonical(previous)
    if base.sha(lf) != PRIOR_SHA or lf.count(ANCHOR) != 1:
        raise ValueError("unexpected two-marker overlay")
    result = lf.replace(ANCHOR, REPLACEMENT, 1)
    if base.sha(result) != NEW_SHA:
        raise ValueError("unexpected three-marker overlay")
    return result.replace(b"\n", b"\r\n") if b"\r\n" in data else result

if __name__ == "__main__":
    base.main(overlay)
