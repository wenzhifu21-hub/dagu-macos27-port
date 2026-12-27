// SPDX-License-Identifier: BSD-2-Clause-Patent
// Software CDC peer. argv is a test plan of alternating page/count pairs.
// Only the handshake and replies come in on stdin. Return each generated
// request and then the bytes delivered by RootWire::take for independent checks.
#include "DaguUsbRoot.h"
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

using namespace dagu_cdc;
static RootWire wire;
static UINT8 buffer[maxPages * 4096];

static bool receive(UINT32 bytes, bool split)
{
    static constexpr UINT32 fragments[] = {1, 7, 15, 64, 511, 512, 8192, bulkBytes};
    for (UINT32 n = 0; bytes; ++n) {
        UINT32 length = split && n < sizeof(fragments)/sizeof(fragments[0]) ? fragments[n] : bulkBytes;
        if (length > bytes) length = bytes;
        if (fread(buffer, 1, length, stdin) != length) return false;
        wire.feed(buffer, length);
        if (wire.state() == RootWire::Failed) return false;
        bytes -= length;
    }
    return true;
}

static bool sendBytes(const UINT8 *p, UINT32 n)
{
    return fwrite(p, 1, n, stdout) == n && fflush(stdout) == 0;
}

int main(int argc, char **argv)
{
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) < 0 || _setmode(_fileno(stdout), _O_BINARY) < 0) return 1;
#endif
    if (argc < 3 || argc % 2 != 1 || !receive(8, true) || wire.state() != RootWire::Idle) return 2;
    if (wire.begin(rootBytes / 4096, 1) || wire.begin(rootBytes / 4096 - 1, 2) ||
        wire.begin(0, 0) || wire.begin(0, maxPages + 1)) return 3;
    for (int i = 1; i < argc; i += 2) {
        const UINT64 page = strtoull(argv[i], nullptr, 10);
        const UINT32 count = static_cast<UINT32>(strtoul(argv[i+1], nullptr, 10));
        if (!wire.begin(page, count) || !wire.advance(RootWire::Pending, RootWire::Receiving)) return 4;
        if (!sendBytes(wire.request, requestBytes)) return 5;
        // Alternate exact 32 KiB bursts and deliberately fragmented headers.
        if (!receive(requestBytes + 4096 * count, (i & 2) == 0)) return 6;
        memset(buffer, 0xa5, sizeof(buffer));
        if (!wire.take(buffer, count) || wire.state() != RootWire::Idle) return 7;
        if (!sendBytes(buffer, 4096 * count)) return 8;
    }
    return 0;
}
