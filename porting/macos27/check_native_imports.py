"""Diagnose static XNU link errors before XnuPrelink consumes the native Mach-O."""
from pathlib import Path
import argparse
import struct


def imports(data):
    def require(ok):
        if not ok:
            raise ValueError("malformed arm64e Mach-O or unsupported chained fixup format")

    require(len(data) >= 32)
    magic, cpu, sub, kind, count, span = struct.unpack_from("<6I", data)
    require(magic == 0xfeedfacf and cpu == 0x100000c and sub & 255 == 2 and kind == 2)
    pos, end, fixups = 32, 32 + span, None
    require(end <= len(data) and count <= span // 8)
    for _ in range(count):
        require(pos + 8 <= end)
        cmd, size = struct.unpack_from("<2I", data, pos)
        require(size >= 8 and size % 8 == 0 and pos + size <= end)
        if cmd == 0x80000034:  # LC_DYLD_CHAINED_FIXUPS
            require(size == 16 and fixups is None)
            base, length = struct.unpack_from("<2I", data, pos + 8)
            require(base >= end and length >= 28 and base + length <= len(data))
            fixups = data[base:base + length]
        pos += size
    require(pos == end and fixups is not None)
    version, _, start, strings, n, fmt, compression = struct.unpack_from("<7I", fixups)
    require(version == compression == 0)
    if not n:
        return []
    width = {1: 4, 2: 8, 3: 16}.get(fmt)
    require(width and 28 <= start and start + n * width <= strings < len(fixups))
    result = []
    for i in range(n):
        offset = start + i * width
        word, = struct.unpack_from("<Q" if fmt == 3 else "<I", fixups, offset)
        name = strings + (word >> (32 if fmt == 3 else 9))
        stop = fixups.find(b"\0", name)
        require(stop > name)
        result.append((fixups[name:stop].decode(), bool(word & (1 << (16 if fmt == 3 else 8)))))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    args = parser.parse_args()
    names = imports(args.kernel.read_bytes())
    for symbol, weak in names:
        print(f"unresolved {'weak' if weak else 'strong'} import {symbol}")
    if names:
        raise SystemExit(f"Static kernel contains {len(names)} chained imports")
    print("PASS: zero chained imports")
