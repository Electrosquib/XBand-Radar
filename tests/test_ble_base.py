import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from radar.ble_base import SERVICE_UUID, matches_base, scan_base


def record(address, uuids=()):
    return (SimpleNamespace(address=address, name=None),
            SimpleNamespace(service_uuids=uuids, local_name=None, rssi=-61))


class BLEBaseTests(unittest.TestCase):
    def scanner(self, records):
        class Scanner:
            closed = False
            def __init__(self, detection_callback, scanning_mode):
                self.callback = detection_callback
                if scanning_mode != 'active':
                    raise AssertionError('Expected active scan')
            async def __aenter__(self):
                for device, advertisement in records:
                    self.callback(device, advertisement)
                return self
            async def __aexit__(self, *args):
                Scanner.closed = True
        return Scanner

    def test_target_matches_without_name_or_service_advertisement(self):
        target = '20:6E:F1:6A:58:F2'
        self.assertTrue(matches_base(*record(target.lower()), address=target))
        self.assertFalse(matches_base(*record('AA:BB:CC:DD:EE:FF', [SERVICE_UUID]), address=target))
        scanner = self.scanner([record('AA:BB:CC:DD:EE:FF', [SERVICE_UUID]), record(target)])
        with patch('builtins.print'):
            device = asyncio.run(scan_base(target, scanner_class=scanner))
        self.assertEqual(device.address, target)
        self.assertTrue(scanner.closed)

    def test_automatic_discovery_uses_service_uuid(self):
        scanner = self.scanner([record('AA:BB:CC:DD:EE:FF', [SERVICE_UUID.upper()])])
        with patch('builtins.print'):
            device = asyncio.run(scan_base(scanner_class=scanner))
        self.assertEqual(device.address, 'AA:BB:CC:DD:EE:FF')

    def test_missing_target_reports_radio_observations_and_closes_scan(self):
        scanner = self.scanner([record('other', [SERVICE_UUID]), record('another')])
        with patch('builtins.print'), self.assertRaisesRegex(RuntimeError, 'saw 2 BLE devices, 1 advertising Nordic UART'):
            asyncio.run(scan_base('target', timeout=.001, scanner_class=scanner))
        self.assertTrue(scanner.closed)

    def test_diagnostic_scan_prints_advertisements_without_connecting(self):
        scanner = self.scanner([record('target', [SERVICE_UUID])])
        with patch('builtins.print') as output:
            asyncio.run(scan_base('target', timeout=.001, diagnostic=True, scanner_class=scanner))
        self.assertTrue(any('[SCAN] target' in str(call) and 'RSSI=-61' in str(call) for call in output.call_args_list))
        self.assertTrue(scanner.closed)
