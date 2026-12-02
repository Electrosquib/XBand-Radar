import asyncio
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

import pynmea2

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('rover_bridge', ROOT / 'Positioning/Rover/RTCMBridge.py')
bridge = importlib.util.module_from_spec(spec)
with patch('radar.gnss_config.load_gnss_config', return_value=dict(port='test', baud=115200, gga_hz=10, base_address='base')):
    spec.loader.exec_module(bridge)


def sentence(timestamp='145723.250', coordinates=True):
    fields = [timestamp, '1948.12345678', 'N', '15512.12345678', 'W',
              '4', '18', '.6', '100.5', 'M', '-33.9', 'M', '.5', '0001']
    if not coordinates:
        fields[1:5] = ['', '', '', '']
        fields[5:9] = ['0', '', '', '']
        fields[10:14] = ['', 'M', '', '']
    return str(pynmea2.GGA('GN', 'GGA', fields))


class SerialStub:
    def __init__(self, lines):
        self.data = ('\r\n'.join(lines) + '\r\n').encode('utf-8')
        self.writes = []
        self.on_write = None
    @property
    def in_waiting(self):
        return len(self.data)
    def read(self, count):
        data, self.data = self.data[:count], self.data[count:]
        return data
    def write(self, data):
        self.writes.append(data)
        if self.on_write:
            self.on_write(data)
        return len(data)
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass


class BridgeTests(unittest.TestCase):
    def test_missing_or_malformed_timestamp_never_posts_a_fix(self):
        with patch.object(bridge.requests, 'post') as post:
            for timestamp in ('', 'bad-time'):
                with self.assertRaisesRegex(ValueError, 'UTC time'):
                    bridge.post_to_api(pynmea2.parse(sentence(timestamp), check=True))
            post.assert_not_called()

    def test_no_fix_keeps_missing_coordinates_null(self):
        with patch.object(bridge.requests, 'post') as post:
            bridge.post_to_api(pynmea2.parse(sentence(coordinates=False), check=True))
            payload = post.call_args[1]['json']
        self.assertIsNone(payload['lat'])
        self.assertIsNone(payload['lon'])
        self.assertIsNone(payload['alt'])
        self.assertEqual(payload['gps_qual'], 0)
        self.assertEqual(payload['num_sats'], 0)

    def test_monitor_survives_invalid_gga_and_delivers_next_fixed_position(self):
        valid = sentence()
        rover = SerialStub([sentence(''), sentence('bad-time'), '$GNGGA,\ufffd*00', valid])
        async def run():
            task = asyncio.create_task(bridge.monitor_nmea(rover, bridge.RTCMChecker()))
            try:
                for _ in range(100):
                    await asyncio.sleep(.01)
                    if post.call_count:
                        break
                self.assertFalse(task.done(), 'Invalid navigation must not kill the monitor')
                self.assertEqual(post.call_count, 1)
                payload = post.call_args[1]['json']
                self.assertTrue(payload['timestamp'].startswith('14:57:23.250000'))
                self.assertEqual(payload['gps_qual'], 4)
                self.assertEqual(payload['raw_nmea'], valid)
                self.assertAlmostEqual(payload['lat'], 19 + 48.12345678 / 60)
                self.assertAlmostEqual(payload['lon'], -(155 + 12.12345678 / 60))
                self.assertEqual(payload['data_age'], .5)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        with patch.object(bridge.requests, 'post') as post, patch('builtins.print'):
            asyncio.run(run())

    def test_rtcm_forwarding_continues_with_missing_gga_time(self):
        rover = SerialStub([sentence('')])
        packets = [b'\xd3\x00\x01a', b'\xd3\x00\x01b']
        async def discovered(*args, **kwargs):
            return 'base'
        class Client:
            def __init__(self, device, disconnected_callback):
                self.disconnected_callback = disconnected_callback
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                pass
            async def start_notify(self, characteristic, callback):
                for packet in packets:
                    callback(characteristic, packet)
                def on_write(data):
                    if data == packets[-1]:
                        self.disconnected_callback(self)
                rover.on_write = on_write
        with patch.object(bridge, 'scan_base', discovered), patch.object(bridge, 'BleakClient', Client), \
                patch.object(bridge.serial, 'Serial', return_value=rover), patch('builtins.print'):
            # Only the deliberate simulated peer disconnect should end the bridge.
            with self.assertRaisesRegex(RuntimeError, '^BLE disconnected$'):
                asyncio.run(asyncio.wait_for(bridge.bridge(), timeout=2))
        self.assertEqual([data for data in rover.writes if data.startswith(b'\xd3')], packets)
