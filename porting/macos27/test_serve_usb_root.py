"""Host-only tests. No real serial module, device, or installation credentials are used."""
from copy import deepcopy
import hashlib
import io
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import serve_usb_root as server
import test_recover_signed_root as fixtures


def request(seq=1, count=1, page=0, command=b'DAGURD01'):
    return struct.pack('<8sIIQ', command, seq, count, page)


class Channel:
    def __init__(self, data, short_at=None):
        self.incoming = io.BytesIO(data)
        self.events = []
        self.writes = []
        self.short_at = short_at
        self.closed = False
        self.timeout = server.FIRST_REQUEST_TIMEOUT
        self.read_timeouts = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def reset_input_buffer(self):
        self.events.append('input')

    def reset_output_buffer(self):
        self.events.append('output')

    def read(self, size):
        self.events.append('read')
        self.read_timeouts.append(self.timeout)
        return self.incoming.read(min(size, 7))  # fragment each serial header

    def write(self, data):
        self.events.append('write')
        self.writes.append(data)
        return len(data) - int(len(self.writes) == self.short_at)


class ProtocolTests(unittest.TestCase):
    def test_only_first_request_uses_one_shared_timeout(self):
        channel = Channel(request() + request(seq=2))
        with patch.object(server.time, 'monotonic', side_effect=[0, 4, 10, 15, 25]):
            result = server.exchange(channel, io.BytesIO(bytes(4096)))
        self.assertEqual(result['requests'], 2)
        self.assertEqual(channel.read_timeouts, [135, 131, 125, 120] + [None] * 5)
        self.assertIsNone(channel.timeout)

    def test_first_request_fragments_cannot_extend_deadline(self):
        channel, image = Channel(request()), Mock()
        with patch.object(server.time, 'monotonic', side_effect=[0, 134, 135]), \
                self.assertRaisesRegex(ValueError, 'first USB root request timed out.*14/24'):
            server.exchange(channel, image)
        self.assertEqual(channel.read_timeouts, [135, 1])
        self.assertEqual(channel.writes, [server.HELLO])
        self.assertFalse(image.mock_calls)

    def test_milestones_only_after_a_completed_reply(self):
        records = io.StringIO()
        with patch.object(sys, 'stderr', records):
            observe = server.milestones({'OS.vroot': (32, 4), 'OS': (1, 2)})
            channel = Channel(request() + request(2, page=32) + request(3, page=33) + request(4, page=1),
                              short_at=5)
            with self.assertRaisesRegex(ValueError, 'short serial write'):
                server.exchange(channel, io.BytesIO(b'Z' * 34 * 4096), observe)
        lines = records.getvalue().splitlines()
        self.assertEqual(len(lines), 4)
        self.assertIn('host wrote the complete handshake', lines[0])
        self.assertIn('first valid read: request 1, page 0, count 1', lines[1])
        self.assertIn('directory, request 1', lines[2])
        self.assertIn('OS.vroot, request 2', lines[3])
        self.assertNotIn('ZZ', records.getvalue())

    def test_milestones_distinguish_short_hello_bad_request_and_failed_first_reply(self):
        for channel, expected in [(Channel(request(), short_at=1), []),
                                  (Channel(request(seq=2)), ['complete handshake']),
                                  (Channel(request(), short_at=2), ['complete handshake', 'first valid read'])]:
            records = io.StringIO()
            with patch.object(sys, 'stderr', records), self.assertRaises(ValueError):
                server.exchange(channel, io.BytesIO(bytes(4096)), server.milestones({}))
            lines = records.getvalue().splitlines()
            self.assertEqual(len(lines), len(expected))
            for line, message in zip(lines, expected):
                self.assertIn(message, line)

    def test_fragmented_live_reads_binary_transparency(self):
        data = bytes(range(256)) * 16 * 33
        first, second = request(count=32, page=1), request(seq=2)
        channel = Channel(first + second)
        image = io.BytesIO(data)
        result = server.exchange(channel, image)
        self.assertEqual(channel.events[:4], ['input', 'output', 'write', 'read'])
        self.assertEqual(channel.writes, [b'DAGUHI01', first + data[4096:], second + data[:4096]])
        self.assertEqual(result, dict(requests=2, data_bytes=len(data)))
        self.assertEqual(image.getvalue(), data)

    def test_final_page(self):
        self.assertEqual(server.ROOT_BYTES, 17603493888)
        last = 4297727
        frame = request(page=last)
        channel = Channel(frame)
        image = Mock()
        image.seek.return_value = last * 4096
        image.read.return_value = bytes(4096)
        server.exchange(channel, image)
        image.seek.assert_called_once_with(17603493888 - 4096)
        image.read.assert_called_once_with(4096)
        self.assertEqual(channel.writes, [b'DAGUHI01', frame + bytes(4096)])

    def test_reject_bad_requests_before_any_image_access(self):
        invalid = [request(seq=0), request(seq=2), request(command=b'DAGUWR01'), request(command=b'../other'),
                   request(count=0), request(count=33), request(count=0xffffffff), request(page=4297728),
                   request(page=4297727, count=2), request(page=2**64-1), request()[:-1], b'console\n']
        for frame in invalid:
            with self.subTest(frame=frame):
                channel, image = Channel(frame), Mock()
                with self.assertRaises(ValueError):
                    server.exchange(channel, image)
                self.assertEqual(channel.writes, [b'DAGUHI01'])
                self.assertFalse(image.mock_calls)

    def test_no_retries(self):
        for short_at in (1, 2):
            channel = Channel(request() + request(2), short_at=short_at)
            with self.assertRaises(ValueError):
                server.exchange(channel, io.BytesIO(bytes(4096)))
            self.assertEqual(len(channel.writes), short_at)
        channel = Channel(request() + request() + request(2))
        with self.assertRaisesRegex(ValueError, 'sequence'):
            server.exchange(channel, io.BytesIO(bytes(4096)))
        self.assertEqual(len(channel.writes), 2)
        self.assertEqual(channel.incoming.tell(), 48)
        channel = Channel(request())
        with self.assertRaisesRegex(ValueError, 'short root'):
            server.exchange(channel, io.BytesIO(bytes(4095)))
        self.assertEqual(channel.writes, [b'DAGUHI01'])

    def test_port_selection_and_serial_options(self):
        a = SimpleNamespace(vid=0x05ac, pid=0x8600, device='COM12')
        b = SimpleNamespace(vid=0x05ac, pid=0x8600, device='COM14')
        other = SimpleNamespace(vid=0x1209, pid=1, device='COM3')
        with patch.object(server.time, 'sleep') as sleep:
            self.assertEqual(server.wait_for_device(Mock(side_effect=[[other], [other, a]])), 'COM12')
            sleep.assert_called_once()
        pending = SimpleNamespace(vid=0x05ac, pid=0x8600, device='')
        with patch.object(server.time, 'sleep') as sleep:
            self.assertEqual(server.wait_for_device(Mock(side_effect=[[pending], [a]])), 'COM12')
            sleep.assert_called_once()
        with self.assertRaisesRegex(ValueError, 'multiple'):
            server.wait_for_device(lambda: [a, b])
        with patch.object(server.time, 'monotonic', side_effect=[0, 300]), self.assertRaisesRegex(ValueError, 'timed out'):
            server.wait_for_device(lambda: [a])
        ports = SimpleNamespace(comports=Mock(side_effect=[[a], [b]]))
        no_port = SimpleNamespace(Serial=Mock())
        with patch.dict(sys.modules, {'serial': no_port, 'serial.tools': SimpleNamespace(),
                                      'serial.tools.list_ports': ports}), patch.object(sys, 'platform', 'win32'):
            with self.assertRaisesRegex(ValueError, 'port changed'):
                server.open_port(None)
        no_port.Serial.assert_not_called()
        for port in ('COM0', 'COM03', r'\\.\COM1', 'COM2\n', 'socket://localhost', 'NUL', None):
            with self.subTest(port=port), self.assertRaises(ValueError):
                server.com_name(port)
        fake = SimpleNamespace(Serial=Mock(), EIGHTBITS=8, PARITY_NONE='N', STOPBITS_ONE=1)
        with patch.dict(sys.modules, {'serial': fake}), patch.object(sys, 'platform', 'win32'):
            server.open_port('com12')
        fake.Serial.assert_called_once_with(port='COM12', baudrate=115200, bytesize=8, parity='N',
                                            stopbits=1, xonxoff=False, rtscts=False, dsrdtr=False,
                                            timeout=135, write_timeout=30)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.directory / 'boot.img'
        self.image = self.directory / 'unixnu-root.img'
        self.source.write_bytes(b'boot fixture')
        self.image.write_bytes(b'A' * 4096)
        (self.directory / 'owner-public.pem').write_bytes(b'public fixture')
        (self.directory / 'root-report.json').write_bytes(b'{}')
        self.args = (self.source, hashlib.sha256(self.source.read_bytes()).hexdigest(), self.directory)
        self.result = dict(input_sha256=self.args[1], kernel_args='-v dagu-usb-root=1', pair_checked=True,
                           root_sha256=hashlib.sha256(self.image.read_bytes()).hexdigest())
        self.verify = self.enterContext(patch.object(server.boot, 'verify', return_value=self.result))
        self.serial = self.enterContext(patch.object(server, 'open_port', side_effect=AssertionError))
        self.enterContext(patch.object(server, 'ROOT_BYTES', 4096))

    def test_dry_run_does_not_open_or_import_serial(self):
        with patch.dict(sys.modules, {'serial': None}):
            result = server.run(*self.args, self.result['root_sha256'])
        self.assertFalse(result['serial_opened'])
        self.assertTrue(result['read_only'] and result['pair_checked'])
        self.verify.assert_called_once_with(self.source, root_dir=self.directory)
        self.serial.assert_not_called()

    def test_serve_needs_explicit_selection(self):
        for options in (dict(serve=True), dict(port='COM1'), dict(wait_device=True),
                        dict(serve=True, wait_device=True, port='COM1'), dict(serve=True, port='COM1:ads')):
            with self.subTest(options=options), self.assertRaises(ValueError):
                server.run(*self.args, **options)
        self.verify.assert_not_called()
        self.serial.assert_not_called()

    def test_pair_configuration_and_root_hash(self):
        cases = [dict(kernel_args=arg) for arg in ('-v', 'dagu-usb-root=0', 'other-dagu-usb-root=1',
                                                   'dagu-usb-root=1 dagu-usb-root=0')]
        cases += [dict(pair_checked=False), dict(root_sha256='0'*64), dict(input_sha256='0'*64)]
        for invalid in cases:
            with self.subTest(invalid=invalid), patch.dict(self.result, invalid), self.assertRaises(ValueError):
                server.run(*self.args, serve=True, wait_device=True)
        with self.assertRaisesRegex(ValueError, 'root SHA-256'):
            server.run(*self.args, '0'*64, serve=True, port='COM5')
        self.serial.assert_not_called()

    def test_refuse_before_verification(self):
        with self.assertRaisesRegex(ValueError, 'boot SHA-256'):
            server.run(self.source, '0'*64, self.directory, serve=True, port='COM3')
        with self.assertRaises(ValueError):
            server.run(Path(r'\\.\PhysicalDrive0'), self.args[1], self.directory, serve=True, port='COM4')
        self.image.write_bytes(bytes(4095))
        with self.assertRaisesRegex(ValueError, '26C5035r'):
            server.run(*self.args, serve=True, port='COM3')
        self.verify.assert_not_called()
        self.serial.assert_not_called()

    def test_invalid_opcode_disconnects(self):
        channel = Channel(request(command=b'DAGUWR01'))
        self.serial.side_effect = None
        self.serial.return_value = channel
        with patch.object(server, 'root_extents', return_value={}), self.assertRaisesRegex(ValueError, 'opcode'):
            server.run(*self.args, serve=True, port='COM6')
        self.assertTrue(channel.closed)
        self.serial.assert_called_once_with('COM6')
        self.assertEqual(channel.writes, [b'DAGUHI01'])
        self.assertEqual(self.image.read_bytes(), b'A' * 4096)

    def test_empty_or_partial_first_request_closes_port_and_image(self):
        self.serial.side_effect = None
        for length in (0, 12, 23):
            channel = Channel(request()[:length])
            self.serial.return_value = channel
            with self.subTest(length=length), patch.object(server, 'root_extents', return_value={}), \
                    self.assertRaisesRegex(ValueError, f'first USB root request timed out.*{length}/24'):
                server.run(*self.args, serve=True, port='COM6')
            self.assertTrue(channel.closed)
            self.assertEqual(channel.writes, [server.HELLO])
            with self.image.open('r+b') as image:
                self.assertTrue(image.writable())

    def test_no_request_is_a_failed_cli_session(self):
        self.serial.side_effect = None
        self.serial.return_value = Channel(b'')
        args = ['serve_usb_root.py', '--boot', str(self.source), '--boot-sha256', self.args[1],
                '--root-dir', str(self.directory), '--root-sha256', self.result['root_sha256'],
                '--serve', '--wait-device']
        stderr, stdout = io.StringIO(), io.StringIO()
        with patch.object(server, 'root_extents', return_value={}), \
                patch.multiple(sys, argv=args, stderr=stderr, stdout=stdout), self.assertRaises(SystemExit) as failure:
            server.main()
        self.assertEqual(failure.exception.code, 1)
        self.assertIn('FAIL: first USB root request', stderr.getvalue())
        self.assertEqual(stdout.getvalue(), '')
        self.assertTrue(self.serial.return_value.closed)

    def test_recheck_directory_before_port_open(self):
        with self.assertRaisesRegex(ValueError, 'invalid root header'):
            server.run(*self.args, serve=True, port='COM6')
        self.serial.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing semantics')
    def test_windows_locks_during_check_and_service(self):
        def verify(*args, **kwargs):
            for path in self.directory.iterdir():
                with self.assertRaises(PermissionError):
                    with path.open('r+b'):
                        self.fail('unexpected concurrent writer')
            return self.result
        self.verify.side_effect = verify
        with server.verified_pair(*self.args) as (image, _):
            self.assertFalse(image.writable())
            verify()
        with self.image.open('r+b') as image:
            self.assertTrue(image.writable())


class SignedPairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.RecoveryTests.setUpClass.__func__(cls)

    def test_real_pair_verification_and_mock_cdc(self):
        # Add the USB switch to the FAT fixture before encoding the Android boot.
        boot = server.boot
        first = boot.decode_chunk(fixtures.transport.FIRST, boot.MIB)
        size_at = first.index(b'UNIXNU~1TOM') + 28
        length, = struct.unpack_from('<I', first, size_at)
        start = first.index(b'version = 1\n[boot]')
        menu = first[start:start+length].replace(b'-v smp=1', b'-v smp=1 dagu-usb-root=1')
        first[start:start+len(menu)] = menu
        struct.pack_into('<I', first, size_at, len(menu))
        with patch.object(boot, 'decode_chunk', return_value=first):
            blob = fixtures.android(fixtures.fileset(self.values))
        self.source.write_bytes(blob)
        digest = hashlib.sha256(blob).hexdigest()
        image = (self.reference / 'unixnu-root.img').read_bytes()
        channel = Channel(request() + request(seq=2, page=len(image)//4096-1))
        with patch.dict(fixtures.root.image, {'plan': lambda: deepcopy(self.report)}), \
                patch.object(server, 'ROOT_BYTES', len(image)), \
                patch.object(boot, 'check_runtime', return_value=1), \
                patch('ram_firmware.check_boot', return_value='fixture') as firmware, \
                patch('check_final_kernel.check'), patch.object(boot, 'check_seed', return_value='fixture'), \
                patch.object(server, 'open_port', return_value=channel) as opened:
            result = server.run(self.source, digest, self.reference, serve=True, wait_device=True)
        firmware.assert_called_once()
        opened.assert_called_once_with(None)
        self.assertTrue(channel.closed)
        self.assertTrue(result['pair_checked'] and result['serial_opened'])
        self.assertEqual(result['data_bytes'], 8192)
        self.assertEqual(result['root_sha256'], hashlib.sha256(image).hexdigest())
        self.assertEqual(channel.writes, [b'DAGUHI01', request()+image[:4096],
                                         request(seq=2, page=len(image)//4096-1)+image[-4096:]])


if __name__ == '__main__':
    unittest.main()
