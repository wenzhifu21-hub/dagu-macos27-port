# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage a board-only variant of UniXNU/RamBlock for the 16 GiB dagu macOS Data seed.

Upstream https://github.com/UniXNU/RamBlock/tree/847e7207056bd9d2b93543b43cc272fdf6ebf57d
Copyright (c) 2026, UniXNU contributors. All rights reserved.
The generated tree carries the complete upstream license. Never edit the component checkout.
"""
import hashlib
from pathlib import Path

REVISION = "847e7207056bd9d2b93543b43cc272fdf6ebf57d"
FILES = {
    "NativeRamBlock.cpp": "ff0d0beb7d01d66326e68b4f32603de5982b4f1f74d2ae3d00e6d92976424280",
    "SeedDisk.h": "d8a654529b5d56703bcf491c3834b407590995eebcb7a26004448990c200e4a0",
    "SparseDisk.h": "5ab6516488b7daaef88e788fffef17195e7d2f74746da2206c6d9ed3a63c8c74",
    "DirectDisk.h": "8ac3e8ba0d35db5bdb8b981ccc13b59ea0259eb4b71e85a50cb3c263cd333641",
    "PersistOverlay.h": "090b8e97cfc056619ab8621d8f4b5e7e20025753d29f958a42a4cdaf0b832b2d",
    "LICENSE": "5b1d3d911103cb0f41641ec0964c5ac1f7e229f57aa072b6ac38bae913a1307b",
}

INCLUDE = '''#include "DirectDisk.h"
#include "DaguDataCow.h"

struct DaguCowOps {
  IOMemoryDescriptor *buffer;
  void *allocate(size_t bytes) { return IOMallocZero(bytes); }
  void release(void *p, size_t bytes) { IOFree(p, bytes); }
  uint64_t read(uint64_t at, void *p, uint64_t n) { return buffer->readBytes(at, p, n); }
  uint64_t copy(uint64_t at, const void *p, uint64_t n) { return buffer->writeBytes(at, p, n); }
};
'''

SELECT = '''    uint32_t requested = 0;
    PE_parse_boot_argn("data-persist", &requested, sizeof(requested));
    const unsigned offered = &native_ufs_store_mode ? native_ufs_store_mode() : 0;
    daguRoute = dagu_data::selectRoute(packedInput, logical, requested, offered);
    if (daguRoute == dagu_data::Route::Refuse) {
      IOLog("NativeRamBlock: rejected Data geometry or persistence mode %u/%u\\n", requested, offered);
      return false;
    }
    if(logical>0x80000000ULL){'''

IO = '''  if (isBig && daguRoute == dagu_data::Route::Volatile) {
    DaguCowOps ops = {buffer};
    const bool write = buffer->getDirection() == kIODirectionOut;
    actual = daguCow.io(big, write, block * 512, bytes, ops, noMemory);
    __atomic_fetch_add(write ? &native_ram_block_writes : &native_ram_block_reads, 1, __ATOMIC_RELAXED);
    native_ram_block_resident_bytes = big.resident + daguCow.resident();
  } else if(sparse.pages||isBig){'''


def adapt(source: str) -> str:
    """Keep the upstream IOKit ABI, registration, seed import, hashing and direct I/O."""
    edits = [
        ('#include "DirectDisk.h"', INCLUDE),
        ('extern unsigned long gPhysBase, gPhysSize;',
         'extern unsigned long gPhysBase, gPhysSize;\n'
         'volatile uint64_t dagu_data_cow_limit_bytes = dagu_data::kLimit;'),
        ('  SeedDisk big = {};', '  SeedDisk big = {};\n'
         '  dagu_data::Cow daguCow;\n'
         '  dagu_data::Route daguRoute = dagu_data::Route::Refuse;'),
        ('    unsigned mode = &native_ufs_store_mode ? native_ufs_store_mode() : 0;',
         '    const unsigned mode = daguRoute == dagu_data::Route::Persistent ? 2U : 0U;'),
        ('bool ready=available();',
         'bool ready=available() && (daguRoute == dagu_data::Route::Volatile || direct);'),
        ('  if(packed)range=packed;', '  if(!packed){map->release();return false;}\n  if(packed)range=packed;'),
        ('    if(logical>0x80000000ULL){', SELECT),
        ('      big.bytes=logical;big.capacity=nonzero;',
         '      isBig=true;big.bytes=logical;big.capacity=nonzero;'),
        ('      isBig=true;sparse.bytes=logical;', '      sparse.bytes=logical;'),
        ('  if(isBig && !direct) {',
         '  if(isBig && !direct && daguRoute != dagu_data::Route::Volatile) {'),
        ('  if(sparse.pages||isBig){', IO),
        ('void NativeRamBlock::free()\n{',
         'void NativeRamBlock::free()\n{\n  DaguCowOps ops = {nullptr};\n  daguCow.clear(ops);'),
        ('  // direct (store-backed) path alone: it needs the persistent store open read-write, or its requests fail.',
         '  // selected dagu RAM COW or the explicitly enabled direct store.'),
    ]
    for before, after in edits:
        if source.count(before) != 1:
            raise SystemExit(f"Unexpected RamBlock source, review adaptation for {before!r}")
        source = source.replace(before, after)
    return source


def stage_ramblock(source: Path, out: Path) -> Path:
    if source.name != "NativeRamBlock.cpp":
        raise SystemExit(f"Unexpected RamBlock source name: {source}")
    staged = out / "macos-cow"
    inputs = {}
    for name, expected in FILES.items():
        original = source.parent / name
        data = original.read_text(encoding="utf-8").encode()
        if hashlib.sha256(data).hexdigest() != expected:
            raise SystemExit(f"Unreviewed {original}, expected UniXNU/RamBlock {REVISION}")
        inputs[name] = data
    inputs["DaguDataCow.h"] = Path(__file__).with_name("DaguDataCow.h").read_bytes()
    notice = (f"// Derived from UniXNU/RamBlock {REVISION}, with dagu volatile Data support.\n"
              "// Copyright (c) 2026, UniXNU contributors. All rights reserved. See LICENSE.\n")
    inputs[source.name] = (notice + adapt(inputs[source.name].decode())).encode()
    staged.mkdir(parents=True, exist_ok=True)
    for name, contents in inputs.items():
        target = staged / name
        if target.resolve() == (source.parent / name).resolve() or target.is_symlink():
            raise SystemExit(f"Refusing to overwrite an upstream input or symlink: {target}")
        if target.exists() and target.stat().st_nlink != 1:
            raise SystemExit(f"Refusing to overwrite a hard link: {target}")
        target.write_bytes(contents)
    return staged / source.name
