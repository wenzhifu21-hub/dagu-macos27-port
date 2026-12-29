# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build a reversible source plan for dagu's DXE RAM discovery, without writing the checkout."""
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

DRIVER = 'Silicon/Silicium/SiliciumPkg/Drivers/RamManagerDxe/RamManager.c'
LIBRARY = 'Silicon/Qualcomm/QcomPkg/Library/RamManagerLib/RamManager.c'
INF = 'Silicon/Qualcomm/QcomPkg/Library/RamManagerLib/RamManagerLib.inf'

# hysonli1/UniXNU-uefi-dagu dbfb86c09ec253a61535ea4096abe8b4f164b510.
# Input and expected output SHA-256, with LF endings.
PINS = {
    DRIVER: ('f21045e2ca73208d3dc55a1bcadae71bcf55cd2c60baafd68d6664a51398e527',
             '78caae590b962e71e5bb1c71f8dc729485e9438f94e7a4426f3cd51687417805'),
    LIBRARY: ('a857d76eb2e34dd0b7ebace3dd01bc63d3ccaaf4a3e3feb7d903a13fd3cce12f',
              '8f5270cc16a75c814a465d6599d38acbc2aa1470d1be5d290520eda902c70520'),
    INF: ('15144b9a138b55919c19826bacef0f8c303154085a51d381f0f0e7b642a6e361',
          'bc4b820a69adf0da9a0434b250b7f6adcb577c7180943f561de512d28b4735b0'),
}
PATCH_SHA256 = '81f016834d22d9bb482924623a918c5c6db81b36d03bd04cd60a4903417f1faf'


def _verified(data, digest, name):
    lf = data.replace(b'\r\n', b'\n')
    if sha256(lf).hexdigest() != digest or (data != lf and data != lf.replace(b'\n', b'\r\n')):
        raise ValueError('unexpected RAM discovery source: ' + name)
    return lf


def stage_plan(root):
    """Return the Path -> (before, after) mapping consumed by ram_firmware.staged."""
    root = Path(root).resolve(strict=True)
    diff = Path(__file__).with_name('dagu-ram.patch')
    patch = _verified(diff.read_bytes(), PATCH_SHA256, diff.name)
    originals = {}
    plan = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, (before, _) in PINS.items():
            path = root / name
            if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError('expected regular RAM discovery source: ' + name)
            originals[name] = path.read_bytes()
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_verified(originals[name], before, name))

        subprocess.run(['git', 'apply', '--no-index', '--whitespace=error', '-'],
                       cwd=work, input=patch, check=True)
        for name, (_, after) in PINS.items():
            changed = _verified((work / name).read_bytes(), after, name)
            original = originals[name]
            if b'\r\n' in original:
                changed = changed.replace(b'\n', b'\r\n')
            plan[root / name] = original, changed
    return plan
