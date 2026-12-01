"""Architecture selection and coherent imaging without PyTorch."""
import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from radar import runtime
from radar.config import C
from radar.devices import Capture
from radar.dsp import range_compress
from radar.imaging import run_job, validate_settings
from radar.numpy_bp import backproject
from radar.storage import SessionWriter
from test_radar import ROOT, cfg, target_iq, web


class KuiperTests(unittest.TestCase):
    def test_32_bit_capabilities_and_defaults(self):
        with patch('radar.runtime.pointer_bits', return_value=32):
            info=runtime.capabilities()
            self.assertEqual(info['default_imaging_engine'],'numpy')
            self.assertEqual(info['imaging_engines'],['numpy'])
            self.assertEqual(validate_settings({})['nx'],128)
            self.assertEqual(runtime.select_engine('auto'),'numpy')
            with self.assertRaisesRegex(ValueError,'32-bit Pi'):
                runtime.select_engine('torchbp')
            with self.assertRaises(ValueError):
                validate_settings(dict(nx=1024))

    def test_64_bit_retains_torchbp_and_explicit_numpy(self):
        with patch('radar.runtime.pointer_bits', return_value=64):
            self.assertEqual(runtime.select_engine('auto'),'torchbp')
            self.assertEqual(runtime.select_engine('numpy'),'numpy')

    @unittest.skipIf(sys.version_info < (3, 8), 'Native interpreter already checks syntax')
    def test_runtime_has_python37_syntax(self):
        paths=list((ROOT/'radar').glob('*.py'))+[ROOT/'Web App/api.py',ROOT/'Positioning/Rover/RTCMBridge.py']
        for path in paths:
            ast.parse(path.read_text(),filename=str(path),feature_version=(3,7))

    def test_numpy_phase_coherent_focus_and_block_boundaries(self):
        c=cfg()
        positions=np.column_stack([np.linspace(-.7,.7,40),np.zeros(40),np.full(40,.5)])
        target=np.array([.3,4.,0.])
        profiles=[]
        for p in positions:
            rp,_=range_compress(target_iq(c,np.linalg.norm(target-p)),c)
            profiles.append(rp[0,0])
        profiles=np.array(profiles)
        grid=dict(x=(.1,.5),y=(3.8,4.2),nx=16,ny=16)
        image=backproject(profiles,positions,grid,c.phase_reference_hz,c.range_spacing_m)
        blocked=backproject(profiles,positions,grid,c.phase_reference_hz,c.range_spacing_m,pixel_block_size=17)
        np.testing.assert_allclose(image,blocked,atol=1e-10)
        self.assertGreater(abs(image[8,8])/len(positions),.9)
        distance=np.linalg.norm(positions-target,axis=1)
        k=distance/c.range_spacing_m;lo=k.astype(int);alpha=k-lo
        sample=(1-alpha)*profiles[np.arange(len(profiles)),lo]+alpha*profiles[np.arange(len(profiles)),lo+1]
        expected=np.sum(sample*np.exp(4j*np.pi*c.phase_reference_hz*distance/C))
        np.testing.assert_allclose(image[8,8],expected,atol=1e-8)

    def test_32_bit_job_saves_complex_image_without_torch(self):
        c=cfg()
        raw=target_iq(c,4)
        rp,ranges=range_compress(raw,c)
        stamps=np.array([9_000_000_000_000_000+i*500_000 for i in range(4)],dtype=np.int64)
        capture=Capture(raw,stamps,np.zeros(4),np.zeros((4,3)),1,'synthetic',True)
        with tempfile.TemporaryDirectory() as directory:
            with patch('radar.runtime.pointer_bits',return_value=32):
                writer=SessionWriter(directory,'32 bit',c,None,[])
                writer.append(capture,rp,ranges);writer.close()
                job=writer.path/'reconstructions'/'numpy';job.mkdir(parents=True)
                with patch.dict(sys.modules,{'torch':None,'torchbp':None}):
                    run_job(writer.path,job,validate_settings(dict(nx=16,ny=16)))
            state=json.loads((job/'job.json').read_text())
            self.assertEqual(state['status'],'complete',state.get('error'))
            self.assertEqual(state['engine'],'numpy')
            self.assertEqual(state['runtime']['python_bits'],32)
            self.assertNotIn('torch_version',state)
            self.assertTrue((job/'preview.png').is_file())
            with np.load(job/'image.npz',allow_pickle=False) as a:
                self.assertTrue(np.iscomplexobj(a['image']))
            with np.load(writer.path/'chunk_000000.npz',allow_pickle=False) as a:
                np.testing.assert_array_equal(a['chirp_monotonic_ns'],stamps)
                self.assertEqual(a['chirp_monotonic_ns'].dtype,np.dtype('int64'))

    def test_api_exposes_32_bit_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch('radar.runtime.pointer_bits',return_value=32):
                app=web.create_app(directory)
                try:
                    status=app.test_client().get('/api/status').get_json()
                    self.assertEqual(status['runtime']['python_bits'],32)
                    self.assertEqual(status['runtime']['default_imaging_engine'],'numpy')
                    self.assertEqual(status['config']['phaser_uri'],'ip:127.0.0.1')
                finally:
                    app.extensions['cleanup']()
