# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bounded observation of a QEMU 11.2 virt EL1 guest, without a debugger."""

from bisect import bisect_right
from collections import Counter
import re
import subprocess
import threading


CPUS = ('cortex-a55', 'cortex-a76', 'max')
RAM_MIB = (8320, 9216)
FREQUENCY = 19_200_000
MAX_BYTES = 512 * 1024
MAX_FAULTS = 8
REFERENCE_DATA_ABORTS = 84
MILESTONES = ('_arm_init', '_cpu_data_init', '_PE_init_platform', '_arm_vm_init',
              '_arm_vm_prot_init', '_PE_init_printf', '_machine_startup',
              '_kernel_bootstrap', '_kernel_bootstrap_thread', '_panic')
CREATE_FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def command(qemu, cpu, ram_mib, pcs):
    """The two fixed, raw, local loader inputs are the only guest file interfaces."""
    if cpu not in CPUS or ram_mib not in RAM_MIB or not pcs:
        raise ValueError('unsupported CPU or RAM, or no trace points')
    return _command(qemu, cpu, ram_mib, pcs, 'guest.bin', 'int,cpu')


PLATFORM_FILES = {
    'physical-map-control': 'guest.bin',
    'virt-gic-only': 'virt-gic.bin',
    'virt-single-cpu': 'virt-guest.bin',
}


def platform_command(qemu, pcs, *, platform):
    """Fixed one-vCPU platform control. This only traces selected program counters."""
    if not isinstance(platform, str) or platform not in PLATFORM_FILES or not pcs:
        raise ValueError('invalid platform control')
    guest = PLATFORM_FILES[platform]
    return _command(qemu, 'cortex-a710', 9216, pcs, guest, 'cpu') + [
        '-icount', 'shift=0,align=off,sleep=off']


def _command(qemu, cpu, ram_mib, pcs, guest, logging):
    return [str(qemu), '-machine', 'virt,gic-version=3,virtualization=off,secure=off',
            '-accel', 'tcg,thread=single', '-cpu', f'{cpu},cntfrq={FREQUENCY}',
            '-smp', '1', '-m', f'{ram_mib}M', '-no-reboot', '-nodefaults',
            '-no-user-config', '-monitor', 'none', '-display', 'none', '-nic', 'none',
            '-serial', 'stdio', '-device', f'loader,file={guest},addr=0xc1004000,force-raw=on',
            '-device', 'loader,file=entry.bin,addr=0x40200000,force-raw=on,cpu-num=0',
            '-d', logging, '-dfilter', ','.join(f'{pc:#x}+4' for pc in pcs)]


class Trace:
    """Only retain whitelisted metadata. Never copy complete CPU or serial dumps."""

    def __init__(self, pcs, args_pa, args_va):
        self.pcs = pcs
        self.args = {'__start': args_pa, '_start_first_cpu': args_pa, '_arm_init': args_va}
        self.banner = {}
        self.entering = False
        self.stages = []
        self.counts = Counter()
        self.returns = 0
        self.abort_stack = []
        self.unpaired_return = False
        self.sites = []
        self.pending = None

    def line(self, data):
        text = data.decode('ascii', 'replace').strip()
        if match := re.fullmatch(r'ENTRY-PROBE: (CurrentEL|MMFR0|CNTFRQ)=(0x[0-9a-f]+)', text):
            key, value = match.groups()
            if key in self.banner:
                raise ValueError('duplicate entry banner')
            self.banner[key] = int(value, 16)
        elif text == 'ENTRY-PROBE: entering unchanged kernel':
            if (self.entering or self.banner.get('CurrentEL') != 4 or
                    self.banner.get('CNTFRQ') != FREQUENCY or 'MMFR0' not in self.banner):
                raise ValueError('missing or incorrect EL1 / counter evidence')
            self.entering = True
        elif match := re.match(r'PC=([0-9a-f]{16}) X00=([0-9a-f]{16})\b', text):
            pc, arg = (int(x, 16) for x in match.groups())
            stage = self.pcs.get(pc)
            if not stage:
                return None
            if self.pending or not self.entering or (stage in self.args and arg != self.args[stage]):
                raise ValueError('unexpected CPU handoff register or boot sequence')
            if stage not in self.stages:
                self.stages.append(stage)
            if stage == '_panic':
                return 'panic'
        elif match := re.fullmatch(r'Taking exception (\d+) \[[^]]+\] on CPU 0', text):
            if self.pending is not None:
                raise ValueError('incomplete exception record')
            self.pending = {'number': int(match[1])}
        elif self.pending is not None:
            if match := re.fullmatch(r'\.\.\.from EL(\d) to EL(\d)', text):
                self.pending.update(source=int(match[1]), target=int(match[2]))
            elif match := re.fullmatch(r'\.\.\.with ESR 0x[0-9a-f]+/(0x[0-9a-f]+)', text):
                self.pending['esr'] = int(match[1], 16)
            elif match := re.fullmatch(r'\.\.\.with ELR (0x[0-9a-f]+)', text):
                self.pending['elr'] = int(match[1], 16)
            elif match := re.match(r'\.\.\.to EL1 PC (0x[0-9a-f]+) PSTATE ', text):
                event, self.pending = self.pending, None
                if (event.get('source'), event.get('target')) != (1, 1) or not {'elr', 'esr'} <= event.keys():
                    raise ValueError('incomplete or unexpected EL1 exception')
                event['vector'] = int(match[1], 16)
                self.counts[event['number']] += 1
                if event['number'] == 4:
                    self.abort_stack.append(event['elr'])
                if event['number'] in (1, 7):
                    event['stage'] = self.stages[-1] if self.stages else None
                    self.sites.append(event)
                    if len(self.sites) == MAX_FAULTS:
                        return 'fault-limit'
        elif match := re.fullmatch(r'Exception return from AArch64 EL1 to AArch64 EL1 PC (0x[0-9a-f]+)', text):
            self.returns += 1
            if not self.abort_stack or self.abort_stack.pop() != int(match[1], 16):
                self.unpaired_return = True
        return None

    def result(self, cpu, stop, guest, size):
        """Separate matching this experiment from any claim about boot success."""
        ready = (self.stages[:3] == ['__start', '_start_first_cpu', '_arm_init'] and
                 not self.pending and not self.unpaired_return and not self.abort_stack and
                 all(event['vector'] == guest.vector for event in self.sites))
        sites = [guest.explain(event) for event in self.sites]
        matched = False
        if ready and cpu != 'max' and stop == 'fault-limit' and len(sites) == MAX_FAULTS:
            matched = (len(self.stages) == 3 and self.counts == {1: MAX_FAULTS} and
                       all(event['stage'] == '_arm_init' for event in self.sites) and
                       all(s['number'] == 1 and s['esr'] == '0x2000000' for s in sites) and
                       sites[0]['site'] == '_arm_init+0x5d4' and sites[0]['instruction'] == 'pacda' and
                       all(s['site'] == 'fleh_dispatch64+0x0' and s['instruction'] == 'pacia'
                           for s in sites[1:]))
        if ready and cpu == 'max' and stop == 'panic':
            matched = (tuple(self.stages[2:]) == MILESTONES and len(sites) == 1 and
                       self.sites[0]['stage'] == '_kernel_bootstrap_thread' and
                       self.returns == REFERENCE_DATA_ABORTS and self.counts == {4: self.returns, 7: 1} and
                       sites[0]['number'] == 7 and sites[0]['esr'] == '0xf200bffc' and
                       sites[0]['site'] == '_vm_sanitize_addr_size+0x1e4' and sites[0]['instruction'] == 'brk')
        return dict(cpu=cpu, stopped_by=stop, matched_sixth_trace=matched, bytes_read=size,
                    probe=self.banner, observed=self.stages, exception_counts=dict(self.counts),
                    el1_returns=self.returns, unpaired_return=self.unpaired_return,
                    pending_data_aborts=len(self.abort_stack), undefined_or_breakpoint=sites)


def capture(cmd, cwd, env, trace, seconds):
    """Read at most 512 KiB, kill the single local emulator on timeout, always reap it."""
    if not 1 <= seconds <= 60:
        raise ValueError('per-CPU timeout must be 1..60 s')
    process = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               creationflags=CREATE_FLAGS)
    timed_out = threading.Event()

    def timeout():
        if process.poll() is None:
            timed_out.set()
            process.kill()

    timer = threading.Timer(seconds, timeout)
    timer.start()
    seen = 0
    stop = None
    try:
        while seen < MAX_BYTES:
            line = process.stdout.readline(min(MAX_BYTES - seen, 4096))
            if not line:
                break
            seen += len(line)
            if not line.endswith(b'\n'):
                if seen == MAX_BYTES or timed_out.is_set():
                    break
                raise ValueError('oversize or truncated QEMU output line')
            stop = trace.line(line)
            if stop:
                break
    finally:
        timer.cancel()
        timer.join()
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdout.close()
    if timed_out.is_set():
        return 'time-limit', seen
    if seen == MAX_BYTES and not stop:
        return 'byte-limit', seen
    if not stop:
        raise ValueError(f'QEMU exited before a terminal observation (code {process.returncode})')
    return stop, seen


class Symbols:
    """Only resolve addresses against the verified, unchanged kernel collection."""

    def __init__(self, kernel, symbols):
        import capstone
        self.disassembler = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)
        self.kernel = kernel
        self.vector = symbols['_ExceptionVectorsBase']
        self.names = {addr: name for name, addr in symbols.items() if kernel.executable(addr)}
        self.addresses = sorted(self.names)

    def explain(self, event):
        addr = event['elr']
        index = bisect_right(self.addresses, addr) - 1
        site, mnemonic = None, None
        if index >= 0 and self.kernel.executable(addr):
            base = self.addresses[index]
            name = self.names[base]
            if name in ('_arm_init', 'fleh_dispatch64', '_vm_sanitize_addr_size'):
                site = f'{name}+{addr-base:#x}'
            instruction = next(self.disassembler.disasm(self.kernel.read(addr, 4), addr), None)
            if instruction:
                mnemonic = instruction.mnemonic
        return dict(number=event['number'], after=event['stage'], esr=hex(event['esr']), elr=hex(addr),
                    vector=hex(event['vector']), site=site, instruction=mnemonic)
