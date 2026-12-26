/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Temporary dagu macOS27 single-APFS build bridge.
 * VerifiedRoot is not built on this target (no verified policy assets). The official
 * macos owner boot-manifest code still has one strong reference to this symbol.
 * Returned failure means the manifest publisher does nothing; single-APFS early-return path
 * never relies on that manifest. Replace when a real VerifiedRoot bundle is built. */
#include <sys/types.h>
#include <stdint.h>

extern "C" int native_verified_block_manifest_sha384(dev_t device, const char *uuid, uint8_t digest[48])
{
    (void)device; (void)uuid;
    for (unsigned i = 0; i < 48; ++i) digest[i] = 0;
    return 0;
}
