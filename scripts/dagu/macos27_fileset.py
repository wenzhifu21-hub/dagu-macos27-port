"""Bounded read-only access to the arm64e kernel collection used by 26C5035r."""
import struct
from pathlib import Path


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


class Fileset:
    """Keep symbol tables separate. Kext-local names need not be globally unique."""

    def __init__(self, path):
        self.path = Path(path)
        self.blob = self.path.read_bytes()
        self.entries = {}
        self.segments = []
        self._symbols = {}
        for cmd, pos, size in self._commands(0, (12,)):
            if cmd == 0x19:  # LC_SEGMENT_64
                require(size >= 72, 'short segment')
                va, vs, off, fs, _, prot = struct.unpack_from('<4Q2I', self.blob, pos + 24)
                require(off + fs <= len(self.blob), 'segment exceeds file')
                if fs and vs:
                    self.segments.append((va, min(vs, fs), off, prot))
            elif cmd == 0x80000035:  # LC_FILESET_ENTRY
                require(size >= 32, 'short fileset entry')
                vm, off, idx = struct.unpack_from('<QQI', self.blob, pos + 8)
                require(32 <= idx < size, 'invalid entry name offset')
                name = self._string(pos + idx, pos + size)
                require(name and name not in self.entries, f'duplicate/empty entry {name}')
                self.entries[name] = (vm, off)
        require(self.segments and 'com.apple.kernel' in self.entries, 'incomplete kernel fileset')
        self.base = min(s[0] for s in self.segments)
        for name, (vm, off) in self.entries.items():
            require(self.offset(vm, 32) == off, f'{name}: header mapping mismatch')

    def _string(self, start, end):
        stop = self.blob.find(b'\0', start, end)
        require(stop >= start, 'unterminated Mach-O string')
        return self.blob[start:stop].decode('utf-8')

    def _commands(self, off, kinds):
        require(off + 32 <= len(self.blob), 'short Mach-O header')
        magic, cpu, sub, kind, count, span = struct.unpack_from('<6I', self.blob, off)
        require(magic == 0xfeedfacf and cpu == 0x100000c and sub & 255 == 2 and kind in kinds,
                f'expected arm64e Mach-O of type {kinds} at {off:#x}')
        pos = off + 32
        end = pos + span
        require(end <= len(self.blob) and count <= span // 8, 'bad load command span')
        for _ in range(count):
            require(pos + 8 <= end, 'short load command')
            cmd, size = struct.unpack_from('<II', self.blob, pos)
            require(size >= 8 and size % 8 == 0 and pos + size <= end, 'invalid load command')
            yield cmd, pos, size
            pos += size
        require(pos == end, 'load command size mismatch')

    def uuid(self, entry):
        require(entry in self.entries, f'missing fileset entry {entry}')
        commands = self._commands(self.entries[entry][1], (2, 11))
        uuids = [self.blob[pos+8:pos+24].hex() for c, pos, size in commands if c == 27 and size == 24]
        require(len(uuids) == 1, f'{entry}: expected one LC_UUID')
        return uuids[0]

    def symbols(self, entry):
        if entry in self._symbols:
            return self._symbols[entry]
        require(entry in self.entries, f'missing fileset entry {entry}')
        _, off = self.entries[entry]
        tables = [(p, n) for c, p, n in self._commands(off, (2, 11)) if c == 2]
        require(len(tables) == 1 and tables[0][1] == 24, f'{entry}: expected one LC_SYMTAB')
        start, count, strings, size = struct.unpack_from('<4I', self.blob, tables[0][0] + 8)
        require(start + count * 16 <= len(self.blob) and strings + size <= len(self.blob),
                f'{entry}: truncated symbol/string table')
        result, ambiguous = {}, set()
        for pos in range(start, start + count * 16, 16):
            idx, kind, _, _, va = struct.unpack_from('<IBBHQ', self.blob, pos)
            if kind & 0xee != 0x0e or not va:  # N_SECT, excluding STABs
                continue
            require(idx < size, f'{entry}: invalid symbol name')
            name = self._string(strings + idx, strings + size)
            if result.setdefault(name, va) != va:
                ambiguous.add(name)
        # Local compiler labels can repeat. Never select an arbitrary address.
        for name in ambiguous:
            del result[name]
        self._symbols[entry] = result
        return result

    def offset(self, va, n):
        matches = [off + va - start for start, size, off, _ in self.segments
                   if start <= va and va + n <= start + size]
        require(n > 0 and len(matches) == 1, f'not uniquely backed: {va:#x}+{n:#x}')
        return matches[0]

    def read(self, va, n):
        start = self.offset(va, n)
        return self.blob[start:start+n]

    def word(self, va):
        return struct.unpack('<Q', self.read(va, 8))[0]

    def executable(self, va):
        return va % 4 == 0 and sum(1 for start, size, _, prot in self.segments
                                   if prot & 4 and start <= va and va + 4 <= start + size) == 1

    def slots(self, vtable, count):
        require(vtable % 8 == 0 and count > 0 and self.read(vtable, 16) == bytes(16),
                f'invalid vtable header at {vtable:#x}')
        # The first two words are offset-to-top and RTTI. A chained pointer
        # stores the target relative to the collection, not an absolute VA.
        words = struct.unpack(f'<{count}Q', self.read(vtable + 16, count * 8))
        targets = []
        for i, word in enumerate(words):
            target = self.base + (word & 0xffffffff)
            require(word >> 63 and self.executable(target),
                    f'bad vtable target {vtable:#x}[{i}] = {word:#x}')
            targets.append(target)
        return targets
