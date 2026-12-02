import json
from pathlib import Path
import tempfile
import unittest

from radar.gnss_config import load_gnss_config


class GNSSConfigTests(unittest.TestCase):
    def test_file_survives_new_load_and_environment_overrides_it(self):
        with tempfile.TemporaryDirectory() as root:
            saved = dict(port='/dev/serial/by-id/rover', baud=115200, gga_hz=10,
                         base_address='20:6E:F1:6A:58:F2')
            (Path(root) / 'gnss_settings.json').write_text(json.dumps(saved))
            self.assertEqual(load_gnss_config(root, {}), saved)
            self.assertEqual(load_gnss_config(environ={'RADAR_DATA_DIR': root}), saved)
            overridden = load_gnss_config(root, {'RADAR_GNSS_BAUD': '230400', 'RADAR_GNSS_GGA_HZ': '5'})
            self.assertEqual(overridden, dict(saved, baud=230400, gga_hz=5))
            self.assertEqual(load_gnss_config(root, {}), saved)

    def test_invalid_file_or_rate_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'gnss_settings.json'
            for value in ('{broken', '[]', '{"unknown": 1}', '{"gga_hz": 0}',
                          '{"gga_hz": 2.5}', '{"baud": true}', '{"port": ""}'):
                path.write_text(value)
                with self.assertRaises(ValueError):
                    load_gnss_config(root, {})


    def test_old_settings_and_address_override(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'gnss_settings.json').write_text('{"baud": 115200}')
            self.assertEqual(load_gnss_config(root, {})['base_address'], '')
            self.assertEqual(load_gnss_config(root, {'RADAR_GNSS_BASE_ADDRESS': '20:6E:F1:6A:58:F2'})['base_address'],
                             '20:6E:F1:6A:58:F2')


if __name__ == '__main__':
    unittest.main()
