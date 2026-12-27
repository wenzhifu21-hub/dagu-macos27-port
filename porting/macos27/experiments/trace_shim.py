"""Insert two volatile display checkpoints in the pinned dagu BootShim."""
from hashlib import sha256


def trace_shim(source):
    # x0 is the FDT, x1 the source FD, x5 the destination. The inline
    # code has no stack or call, touches only x9-x12, and avoids a pool.
    text = source.replace(b'\r\n', b'\n')
    if sha256(text).hexdigest() != 'fe358ad44c7b0d907cb15f7d9e51a98b9601607d5fca12c7f6c2780a9d43758e':
        raise ValueError('unexpected BootShim input')
    for index, anchor in enumerate((b'_Start:\n', b'_Entry:\n')):
        address = 0x9c000000 + 4 * (96 * 1600 + 64 + 128 * index)
        code = f"""  movz  x9, #{address & 0xffff}
  movk  x9, #{address >> 16}, lsl #16
  mov   w10, #96
  mov   w11, #0x00ffffff
.Lrow{index}:
  mov   w12, #96
.Lpixel{index}:
  str   w11, [x9], #4
  subs  w12, w12, #1
  b.ne  .Lpixel{index}
  add   x9, x9, #4096
  add   x9, x9, #1920
  subs  w10, w10, #1
  b.ne  .Lrow{index}
  dsb   sy
  isb
"""
        text = text.replace(anchor, anchor + code.encode())
    return text
