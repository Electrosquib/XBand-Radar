import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from radar.config import C, RadarConfig
from radar.devices import Capture, Replay, Simulator, config_from_rf_readback, validate_timing_readback
from radar.dsp import phase_metrics, range_compress
from radar.imaging import prepare_chunk, run_job, validate_settings
from radar.navigation import Navigation, interpolate, lever_arm
from radar.service import RadarService
from radar.runtime import pointer_bits
from radar.storage import SessionWriter, recover_sessions


def cfg(**changes):
    return RadarConfig.from_dict(dict(sample_rate_hz=1_000_000, chirps_per_capture=4, **changes))


def target_iq(config, distance, channel_phase=.3):
    tau = 2*distance/C
    t = np.arange(config.frame_samples)/config.sample_rate_hz
    z = np.exp(-2j*np.pi*(config.rf_start_hz*tau + config.slope_hz_s*tau*t - .5*config.slope_hz_s*tau**2))
    if config.raw_beat_sign == 1:
        z = z.conj()
    z *= np.exp(2j*np.pi*config.tone_hz*t)
    raw = np.zeros((2, config.buffer_samples), dtype=np.complex64)
    for i in range(config.chirps_per_capture):
        start=i*config.frame_samples
        raw[0,start:start+len(z)] = z
        raw[1,start:start+len(z)] = z*np.exp(1j*channel_phase)
    return raw


def wait_for(predicate, timeout=4):
    until = time.monotonic()+timeout
    while time.monotonic()<until:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('Timed out waiting for acquisition')


class DSPTests(unittest.TestCase):
    def test_complex_phase_reference_crop_sign_and_channels(self):
        for sign in (-1, 1):
            c=cfg(raw_beat_sign=sign)
            distance=round(4/c.range_spacing_m)*c.range_spacing_m
            profiles, ranges=range_compress(target_iq(c,distance),c)
            k=int(np.argmax(abs(profiles[0,0])))
            self.assertAlmostEqual(ranges[k],distance,places=6)
            expected=np.exp(-4j*np.pi*c.phase_reference_hz*distance/C)
            self.assertLess(abs(np.angle(profiles[0,0,k]/expected)),1e-5)
            np.testing.assert_allclose(profiles[:,0,k],expected,atol=2e-6)
            self.assertLess(abs(np.angle(profiles[0,1,k]/profiles[0,0,k])-(-sign*.3)),1e-5)
            self.assertTrue(np.iscomplexobj(profiles))

    def test_incomplete_capture_is_rejected(self):
        c=cfg()
        with self.assertRaises(ValueError):
            range_compress(np.zeros((2,100),dtype=complex),c)

    def test_synthetic_aperture_focus_independent_reference(self):
        c=cfg()
        positions=np.column_stack([np.linspace(-.7,.7,70),np.zeros(70),np.full(70,.5)])
        target=np.array([.3,4.,0.])
        profiles=[]
        for p in positions:
            rp,ranges=range_compress(target_iq(c,np.linalg.norm(target-p)),c)
            profiles.append(rp[0,0])
        profiles=np.array(profiles)
        def image_at(point):
            distance=np.linalg.norm(positions-point,axis=1)
            index=distance/c.range_spacing_m
            j=np.floor(index).astype(int);a=index-j
            sample=(1-a)*profiles[np.arange(len(j)),j]+a*profiles[np.arange(len(j)),j+1]
            return abs(np.mean(sample*np.exp(4j*np.pi*c.phase_reference_hz*distance/C)))
        peak=image_at(target)
        self.assertGreater(peak,.9)
        self.assertGreater(peak,image_at(target+np.array([.2,0,0]))*3)
        self.assertGreater(peak,image_at(target+np.array([0,.7,0]))*3)

    def test_phase_qualification_includes_drift(self):
        self.assertTrue(phase_metrics(np.exp(.01j*np.sin(np.arange(100))))['passed_phase'])
        self.assertFalse(phase_metrics(np.exp(1j*np.linspace(0,2,100)))['passed_phase'])

    def test_configuration_validation(self):
        for value in ({'raw_beat_sign':0},{'sample_rate_hz':'bad'},{'mode':'bad'},{'lever_arm_m':[0,0]},{'bandwidth_hz':float('nan')},{'phaser_uri':''}):
            with self.assertRaises(ValueError):
                RadarConfig.from_dict(value)


class HardwareTimingTests(unittest.TestCase):
    def test_rf_quantization_uses_readback_for_range_and_phase(self):
        requested = RadarConfig.from_dict(dict(mode='hardware'))
        effective = config_from_rf_readback(requested, dict(
            frequency_div4_hz=3_000_024_999, bandwidth_div4_hz=124_998_000))
        self.assertEqual(effective.rf_start_hz, requested.rf_start_hz - 4)
        self.assertEqual(effective.bandwidth_hz, 499_992_000)
        self.assertNotEqual(effective.range_spacing_m, requested.range_spacing_m)
        self.assertNotEqual(effective.phase_reference_hz, requested.phase_reference_hz)
        self.assertEqual(effective.frame_samples, requested.frame_samples)
        for sign in (-1, 1):
            # Construct a supported config without derived metadata fields.
            values = {k: v for k, v in effective.metadata().items() if k in RadarConfig.__dataclass_fields__}
            c = RadarConfig.from_dict(dict(values, raw_beat_sign=sign))
            distance = round(8 / c.range_spacing_m) * c.range_spacing_m
            profiles, ranges = range_compress(target_iq(c, distance), c)
            k = np.argmax(abs(profiles[0, 0]))
            self.assertAlmostEqual(ranges[k], distance)
            expected = np.exp(-4j*np.pi*c.phase_reference_hz*distance/C)
            self.assertLess(abs(np.angle(profiles[0, 0, k] / expected)), 1e-5)

    def test_bad_rf_readbacks_include_diagnostics_and_are_rejected(self):
        c = RadarConfig.from_dict(dict(mode='hardware'))
        valid = dict(frequency_div4_hz=3_000_025_000, bandwidth_div4_hz=125_000_000)
        for changes in (dict(frequency_div4_hz=3_000_024_990),
                        dict(frequency_div4_hz=12_000_100_000),
                        dict(bandwidth_div4_hz=124_000_000),
                        dict(bandwidth_div4_hz=0), dict(frequency_div4_hz=float('nan'))):
            with self.assertRaisesRegex(RuntimeError, 'requested .*readback'):
                config_from_rf_readback(c, dict(valid, **changes))

    def test_one_hz_readback_preserves_default_grid(self):
        c = RadarConfig.from_dict(dict(mode='hardware'))
        readback = dict(sample_rate_hz=3_999_999, ramp_time_us=300., frame_length_ms=.5)
        result = validate_timing_readback(c, readback)
        self.assertEqual(result['sample_rate_difference_hz'], -1)
        self.assertAlmostEqual(result['clock_drift_samples_per_buffer'], .016384)
        self.assertAlmostEqual(result['frame_drift_samples_per_burst'], .016)
        for rate in (4_000_000, 4_000_001):
            validate_timing_readback(c, dict(readback, sample_rate_hz=rate))

    def test_larger_or_accumulating_mismatches_are_blocked(self):
        c = RadarConfig.from_dict(dict(mode='hardware'))
        readback = dict(sample_rate_hz=4_000_000, ramp_time_us=300., frame_length_ms=.5)
        for changes in (dict(sample_rate_hz=3_999_998), dict(ramp_time_us=301.),
                        dict(frame_length_ms=.500001), dict(sample_rate_hz=0),
                        dict(frame_length_ms=float('nan'))):
            with self.assertRaises(RuntimeError):
                validate_timing_readback(c, dict(readback, **changes))
        # A tiny per-frame mismatch can become unacceptable in a longer burst.
        long_burst = RadarConfig.from_dict(dict(mode='hardware', chirps_per_capture=256))
        with self.assertRaises(RuntimeError):
            validate_timing_readback(long_burst, dict(readback, sample_rate_hz=3_999_999))

    def test_one_hz_offset_has_bounded_complex_profile_error(self):
        c = RadarConfig.from_dict(dict(mode='hardware'))
        distance = 10.
        tau = 2 * distance / C
        for rate in (3_999_999, 4_000_001):
            raw = np.zeros((2, c.buffer_samples), dtype=np.complex64)
            for chirp in range(c.chirps_per_capture):
                indices = chirp * c.frame_samples + np.arange(c.frame_samples)
                # Independent continuous ADC clock, fixed 500 us TDD trigger,
                # and TX tone generated on the nominal normalized sample grid.
                t = indices / rate - chirp * .0005
                phase = 2 * np.pi * (c.rf_start_hz*tau + c.slope_hz_s*tau*t - .5*c.slope_hz_s*tau**2)
                raw[:, indices] = np.exp(1j*phase + 2j*np.pi*c.tone_hz*indices/c.sample_rate_hz)
            nominal, _ = range_compress(target_iq(c, distance), c)
            actual, _ = range_compress(raw, c)
            k = np.argmax(abs(nominal[0, 0]))
            phase_error = np.rad2deg(np.angle(actual[:, 0, k] / nominal[:, 0, k]))
            self.assertLess(np.max(abs(phase_error)), .5)
            np.testing.assert_allclose(abs(actual[:, 0, k]), abs(nominal[:, 0, k]), rtol=.001)


class NavigationTests(unittest.TestCase):
    def rows(self):
        return [dict(id=1,lat=20,lon=-155,alt=3,geo_sep=10,gps_qual=4,data_age=.5,host_monotonic_ns=1_000_000_000),
                dict(id=2,lat=20.000001,lon=-155,alt=3,geo_sep=10,gps_qual=4,data_age=.5,host_monotonic_ns=2_000_000_000)]

    def test_interpolation_no_extrapolation_or_imu_requirement(self):
        p,v,u,origin=interpolate(self.rows(),[500_000_000,1_500_000_000,2_500_000_000],cfg())
        np.testing.assert_array_equal(v,[False,True,False])
        self.assertGreater(p[1,1],.05)
        self.assertLess(p[1,1],.06)
        self.assertEqual(origin,[20,-155,13])
        self.assertGreater(u[1],0)

    def test_stale_float_and_large_gaps_rejected(self):
        for change in ({'gps_qual':5},{'data_age':4},{'host_monotonic_ns':10_000_000_000}):
            rows=self.rows();rows[1].update(change)
            self.assertFalse(interpolate(rows,[1_500_000_000],cfg())[1][0])

    def test_precision_and_optional_attitude(self):
        n=Navigation()
        row=n.add(dict(timestamp='23:59:59.123456',lat=20,lon=-155,alt=3,gps_qual=4))
        self.assertEqual(row['timestamp'],'23:59:59.123456')
        self.assertIsNone(row['attitude'])
        self.assertFalse(row['attitude_applied'])
        row=n.add(dict(attitude=dict(roll_deg=0,pitch_deg=2,yaw_deg=90)))
        self.assertEqual(row['attitude']['yaw_deg'],90)

    def test_fixed_orientation_lever_arm(self):
        np.testing.assert_allclose(lever_arm(cfg(heading_deg=90,lever_arm_m=[1,0,0])),[1,0,0],atol=1e-8)

    def test_midnight_does_not_wrap_host_clock(self):
        rows=self.rows();rows[0]['timestamp']='23:59:59.750000';rows[1]['timestamp']='00:00:00.750000'
        self.assertTrue(interpolate(rows,[1_500_000_000],cfg())[1][0])


class StorageServiceTests(unittest.TestCase):
    def test_recording_and_replay_use_effective_rf_and_preserve_requested_settings(self):
        with tempfile.TemporaryDirectory() as root:
            service = RadarService(root)
            try:
                service.command('configure', config=dict(mode='hardware'))
                requested = service.cfg
                effective = config_from_rf_readback(requested, dict(
                    frequency_div4_hz=3_000_024_999, bandwidth_div4_hz=124_998_000))
                with patch('radar.service.open_device', return_value=Simulator(effective)):
                    service.command('connect')
                wait_for(lambda: service.preview is not None)
                service.command('record', name='effective-rf')
                wait_for(lambda: service.status()['saved_chirps'] >= 32)
                session = service.writer.path
                service.command('stop')
                self.assertEqual(service.cfg, requested)
                self.assertEqual(service.status()['derived']['range_spacing_m'], effective.range_spacing_m)
                metadata = json.loads((session / 'metadata.json').read_text())
                self.assertEqual(metadata['config']['bandwidth_hz'], effective.bandwidth_hz)
                self.assertEqual(metadata['config']['phase_reference_hz'], effective.phase_reference_hz)
                values = {k: v for k, v in metadata['config'].items() if k in RadarConfig.__dataclass_fields__}
                replay_cfg = RadarConfig.from_dict(dict(values, mode='replay', replay_session=session.name))
                replay = Replay(replay_cfg, root)
                recompressed, ranges = range_compress(replay.capture().raw_iq, replay_cfg)
                with np.load(sorted(session.glob('chunk_*.npz'))[0]) as saved:
                    np.testing.assert_array_equal(recompressed, saved['profiles'])
                    np.testing.assert_array_equal(ranges, saved['ranges_m'])
                service.command('disconnect')
                self.assertEqual(service.processing_cfg, requested)
                persisted = json.loads(service.settings_path.read_text())
                self.assertEqual(persisted['bandwidth_hz'], requested.bandwidth_hz)
            finally:
                service.shutdown()

    def test_settings_survive_restart_without_connecting(self):
        with tempfile.TemporaryDirectory() as root:
            service = RadarService(root)
            configured = dict(mode='hardware', phaser_uri='ip:127.0.0.1',
                              sdr_uri='ip:phaser.local:50901', rx_gain_db=35)
            try:
                service.command('configure', config=configured)
                expected = json.loads(json.dumps(service.status()['config']))
            finally:
                service.shutdown()
            with patch('radar.service.open_device') as open_radio:
                restored = RadarService(root)
                self.assertEqual(restored.status()['config'], expected)
                self.assertEqual(restored.state, 'disconnected')
                self.assertIsNone(restored.qualification)
                self.assertIsNone(restored.device)
                open_radio.assert_not_called()

    def test_invalid_or_unsavable_settings_preserve_configuration(self):
        with tempfile.TemporaryDirectory() as root:
            service = RadarService(root)
            try:
                service.command('configure', config=dict(rx_gain_db=35))
                saved = service.settings_path.read_bytes()
                expected = service.cfg
                with self.assertRaises(ValueError):
                    service.command('configure', config=dict(sample_rate_hz=-1))
                with patch('radar.service.atomic_json', side_effect=OSError('Disk full')):
                    with self.assertRaisesRegex(ValueError, 'Disk full'):
                        service.command('configure', config=dict(rx_gain_db=40))
                self.assertEqual(service.cfg, expected)
                self.assertEqual(service.settings_path.read_bytes(), saved)
            finally:
                service.shutdown()

    def test_invalid_saved_settings_report_error_and_use_defaults(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'settings.json'
            for content in ('{broken', '{"sample_rate_hz": -1}'):
                path.write_text(content)
                service = RadarService(root)
                self.assertEqual(service.state, 'disconnected')
                self.assertEqual(service.cfg.mode, 'simulator')
                self.assertIn('Could not load saved settings', service.error)
                self.assertEqual(path.read_text(), content)

    @unittest.skipIf(pointer_bits() == 32, '32-bit runtime uses NumPy, without Torch')
    def test_missing_torch_explains_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            with patch.dict(sys.modules, {'torch': None}):
                run_job(path, path, validate_settings({}))
            state = json.loads((path / 'job.json').read_text())
            self.assertEqual(state['status'], 'failed')
            self.assertIn('PyTorch is missing', state['error'])
            self.assertIn('scripts/setup_torchbp.sh', state['error'])
            self.assertIn(sys.executable, state['error'])

    def test_atomic_record_recovery_and_replay(self):
        with tempfile.TemporaryDirectory() as root:
            c=cfg();device=Simulator(c);capture=device.capture();rp,r=range_compress(capture.raw_iq,c)
            writer=SessionWriter(root,'test',c,None,[])
            writer.append(capture,rp,r)
            writer.nav_file.close()  # Simulate an interrupted process after commit.
            recover_sessions(root)
            meta=json.loads((writer.path/'metadata.json').read_text())
            self.assertEqual(meta['status'],'interrupted');self.assertEqual(meta['chirps'],4)
            replay_cfg=RadarConfig.from_dict({**{k:v for k,v in meta['config'].items() if k in RadarConfig.__dataclass_fields__},'mode':'replay','replay_session':writer.path.name})
            replay=Replay(replay_cfg,root)
            np.testing.assert_array_equal(replay.capture().raw_iq,capture.raw_iq)
            with self.assertRaises(EOFError):replay.capture()
            self.assertFalse(list(writer.path.glob('*.partial')))

    def test_service_lifecycle_conflicts_and_browser_independence(self):
        with tempfile.TemporaryDirectory() as root:
            s=RadarService(root)
            try:
                s.command('configure',config=dict(sample_rate_hz=1_000_000,chirps_per_capture=4))
                s.command('connect');wait_for(lambda:s.preview is not None)
                with self.assertRaises(ValueError):s.command('configure',config={})
                s.command('record',name='integration')
                wait_for(lambda:s.status()['saved_chirps']>=8)
                self.assertEqual(s.status()['state'],'recording')
                with self.assertRaises(ValueError):s.command('record',name='duplicate')
                session=s.status()['session_id'];s.command('stop');s.command('disconnect')
                meta=json.loads((Path(root)/session/'metadata.json').read_text())
                self.assertEqual(meta['status'],'complete');self.assertGreaterEqual(meta['chunks'],2)
                self.assertEqual(meta['config']['mode'],'simulator')
            finally:s.shutdown()

    def test_storage_failure_stops_acquisition(self):
        with tempfile.TemporaryDirectory() as root:
            s=RadarService(root)
            try:
                s.command('configure',config=dict(sample_rate_hz=1_000_000,chirps_per_capture=4))
                s.command('connect')
                with patch.object(SessionWriter,'append',side_effect=OSError('disk full')), patch('radar.service.traceback.print_exc'):
                    s.command('record',name='fault')
                    wait_for(lambda:s.state=='error')
                self.assertIn('disk full',s.error)
                self.assertIsNone(s.device)
                meta=json.loads(next(Path(root).glob('*/metadata.json')).read_text())
                self.assertEqual(meta['status'],'failed')
                self.assertEqual(meta['missing_captures'],1)
            finally:s.shutdown()

    def test_single_owner_lock(self):
        with tempfile.TemporaryDirectory() as root:
            first,second=RadarService(root),RadarService(root)
            try:
                first.start_worker()
                with self.assertRaises(RuntimeError):second.start_worker()
                first.shutdown()
                second.start_worker()
            finally:
                first.shutdown();second.shutdown()

    def test_stationary_simulator_phase_workflow(self):
        with tempfile.TemporaryDirectory() as root:
            service=RadarService(root)
            try:
                service.command('configure',config=dict(sample_rate_hz=1_000_000,chirps_per_capture=32,simulator_speed_m_s=0))
                service.command('connect')
                wait_for(lambda:service.preview is not None)
                service.command('qualify',range_m=4.03,duration_s=5,channel=0)
                # Advance only the phase-test deadline; preserve real capture timestamps.
                with service.lock:service.test['started']-=6
                wait_for(lambda:service.qualification is not None)
                q=service.qualification
                self.assertTrue(q['passed'],q)
                self.assertFalse(q['phase_convention_verified'])
                self.assertTrue(list((Path(root)/'phase_tests').glob('*.json')))
                self.assertGreater(service.status()['maximum_chirp_gap_s'],0)
            finally:service.shutdown()

    def test_imaging_adapter_preserves_phase_and_excludes_missing_nav(self):
        c=cfg();capture=Simulator(c).capture();rp,r=range_compress(capture.raw_iq,c)
        a=dict(profiles=rp,ranges_m=r,positions_m=capture.positions_m,chirp_monotonic_ns=capture.times_ns,timing_verified=True)
        settings=validate_settings({})
        data,pos,valid,_=prepare_chunk(a,c,[],None,settings)
        np.testing.assert_array_equal(data[:,r<=10],rp[:,0,r<=10]);self.assertTrue(valid.all())
        hardware=RadarConfig.from_dict({**{k:v for k,v in c.metadata().items() if k in RadarConfig.__dataclass_fields__},'mode':'hardware'})
        self.assertFalse(prepare_chunk(a,hardware,[],None,settings)[2].any())


spec=importlib.util.spec_from_file_location('radar_web_api',ROOT/'Web App/api.py')
web=importlib.util.module_from_spec(spec);spec.loader.exec_module(web)


class APITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.app=web.create_app(self.temp.name);self.client=self.app.test_client()

    def tearDown(self):
        self.app.extensions['cleanup']();self.temp.cleanup()

    def test_bridge_loads_saved_settings_after_app_restart(self):
        settings = dict(port='/dev/serial/by-id/test-rover', baud=230400, gga_hz=10,
                        base_address='20:6E:F1:6A:58:F2')
        (Path(self.temp.name) / 'gnss_settings.json').write_text(json.dumps(settings))
        self.app.extensions['cleanup']()
        self.app = web.create_app(self.temp.name)
        self.client = self.app.test_client()
        with patch.dict(web.os.environ, {}, clear=True), patch.object(web.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            self.post('/api/gnss/bridge/start')
            env = launch.call_args[1]['env']
            self.assertEqual(Path(env['RADAR_DATA_DIR']), Path(self.temp.name).resolve())
            self.assertEqual(env['RADAR_GNSS_PORT'], settings['port'])
            self.assertEqual(env['RADAR_GNSS_BAUD'], '230400')
            self.assertEqual(env['RADAR_GNSS_GGA_HZ'], '10')
            self.assertEqual(env['RADAR_GNSS_BASE_ADDRESS'], settings['base_address'])
            self.post('/api/gnss/bridge/stop')

    def post(self,path,body=None):
        result=self.client.post(path,json=body or {})
        self.assertEqual(result.status_code,200,result.get_json())
        return result.get_json()

    def test_dashboard_command_responses_have_full_status(self):
        def check(state):
            self.assertIn('status',state['job'])
            self.assertIn('running',state['bridge'])
            self.assertIn('python_bits',state['runtime'])
            self.assertIn('state',state)
            self.assertIn('config',state)
        check(self.client.get('/api/status').get_json())
        check(self.post('/api/device/configure',dict(sample_rate_hz=1_000_000,chirps_per_capture=4)))
        check(self.post('/api/device/connect'))
        check(self.post('/api/phase-test',dict(range_m=4,duration_s=5)))
        check(self.post('/api/acquisition/stop'))
        check(self.post('/api/acquisition/start',dict(name='status contract')))
        check(self.post('/api/acquisition/stop'))
        check(self.post('/api/device/disconnect'))
        html=self.client.get('/').get_data(as_text=True)
        self.assertIn('dashboard.js?v=',html)

    def test_pages_and_settings_without_imu(self):
        for path in ['/','/data-review','/gnss','/backprojection']:
            response=self.client.get(path)
            self.assertEqual(response.status_code,200,(path,response.get_data(as_text=True)[:500]))
        config=self.post('/api/device/configure',dict(phaser_uri='ip:test.local',sdr_uri='usb:',rx_gain_db=25,tx_gain_db=-30))['config']
        self.assertEqual(config['sdr_uri'],'usb:');self.assertEqual(config['rx_gain_db'],25)
        row=self.post('/api/gnss',dict(timestamp='00:00:00.123456',lat=20,lon=-155,alt=3,gps_qual=4))['data']
        self.assertIsNone(row['attitude'])
        self.assertEqual(self.client.get('/api/gnss').get_json()[0]['timestamp'],'00:00:00.123456')
        self.assertEqual(self.client.post('/api/device/configure',json={'rx_gain_db':999}).status_code,400)

    def test_record_review_download_and_stream(self):
        self.post('/api/device/configure',dict(sample_rate_hz=1_000_000,chirps_per_capture=4))
        self.post('/api/device/connect');self.post('/api/acquisition/start',dict(name='api scan'))
        s=self.app.extensions['radar'];wait_for(lambda:s.status()['saved_chirps']>=8)
        session=s.status()['session_id']
        self.assertEqual(self.client.get(f'/api/sessions/{session}/download').status_code,400)
        response=self.client.get('/api/events',buffered=False)
        self.assertIn(b'data: ',next(iter(response.response)));response.close()
        self.post('/api/acquisition/stop');self.post('/api/device/disconnect')
        detail=self.client.get(f'/api/sessions/{session}').get_json()
        with np.load(Path(self.temp.name)/session/'chunk_000000.npz') as arrays:
            self.assertIn('raw_iq',arrays.files)
        self.assertGreater(detail['metadata']['chirps'],0)
        frame=self.client.get(f'/api/sessions/{session}/profile').get_json()
        self.assertEqual(len(frame['db']),2)
        archive=self.client.get(f'/api/sessions/{session}/download').data
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            self.assertIn(session+'/metadata.json',tar.getnames())
            self.assertIn(session+'/chunk_000000.npz',tar.getnames())
        self.assertEqual(self.client.get(f'/api/sessions/{session}/files/../../navigation.sqlite3').status_code,400)

    def test_worker_missing_dependencies_is_reported_and_conflicts_blocked(self):
        self.post('/api/device/configure',dict(sample_rate_hz=1_000_000,chirps_per_capture=4))
        self.post('/api/device/connect');self.post('/api/acquisition/start',dict(name='image'))
        s=self.app.extensions['radar'];wait_for(lambda:s.status()['saved_chirps']>=4)
        session=s.status()['session_id'];self.post('/api/acquisition/stop')
        self.assertEqual(self.client.post('/api/jobs',json={'session_id':session}).status_code,400)
        self.post('/api/device/disconnect')
        self.post('/api/jobs',dict(session_id=session,settings=dict(nx=16,ny=16)))
        jobs=self.app.extensions['imaging'];wait_for(lambda:not jobs.running,timeout=20)
        state=self.client.get('/api/jobs').get_json()
        self.assertIn(state['status'],['failed','complete'])
        if state['status']=='failed':self.assertTrue(state.get('error'))


if __name__=='__main__':
    unittest.main()
