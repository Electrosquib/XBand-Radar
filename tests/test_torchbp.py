"""Integration checks for the real compiled CPU extension; skipped if absent."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from radar.config import C
from radar.imaging import run_job, validate_settings
from radar.storage import SessionWriter
from test_radar import cfg, target_iq
from radar.devices import Capture
from radar.dsp import range_compress
from radar.numpy_bp import backproject as numpy_backproject

AVAILABLE = importlib.util.find_spec('torch') is not None and importlib.util.find_spec('torchbp') is not None


@unittest.skipUnless(AVAILABLE, 'Install PyTorch and the pinned TorchBP CPU extension')
class TorchBPTests(unittest.TestCase):
    def test_actual_cpu_kernel_matches_independent_complex_sum(self):
        import torch
        import torchbp
        c=cfg()
        pos=np.column_stack([np.linspace(-.7,.7,40),np.zeros(40),np.full(40,.5)]).astype(np.float32)
        target=np.array([.3,4.,0.])
        profiles=[]
        for p in pos:
            rp,_=range_compress(target_iq(c,np.linalg.norm(target-p)),c)
            profiles.append(rp[0,0])
        profiles=np.asarray(profiles)
        grid=dict(x=(.1,.5),y=(3.8,4.2),nx=16,ny=16)
        image=torchbp.ops.backprojection_cart_2d(torch.from_numpy(profiles),grid,c.phase_reference_hz,c.range_spacing_m,torch.from_numpy(pos),beamwidth=2*np.pi).squeeze().numpy()
        expected=np.zeros((16,16),dtype=complex)
        for i,x in enumerate(np.linspace(*grid['x'],16,endpoint=False)):
            for j,y in enumerate(np.linspace(*grid['y'],16,endpoint=False)):
                distance=np.linalg.norm(pos.astype(float)-[x,y,0],axis=1)
                k=distance/c.range_spacing_m;lo=k.astype(int);alpha=k-lo
                sample=(1-alpha)*profiles[np.arange(len(pos)),lo]+alpha*profiles[np.arange(len(pos)),lo+1]
                expected[i,j]=np.sum(sample*np.exp(4j*np.pi*c.phase_reference_hz*distance/C))
        np.testing.assert_allclose(image,expected,atol=.02,rtol=.005)
        numpy_image=numpy_backproject(profiles,pos,grid,c.phase_reference_hz,c.range_spacing_m)
        np.testing.assert_allclose(numpy_image,expected,atol=1e-8,rtol=1e-8)
        np.testing.assert_allclose(image,numpy_image,atol=.02,rtol=.005)

    def test_full_saved_session_job_creates_artifacts(self):
        c=cfg()
        distance=4
        rp,r=range_compress(target_iq(c,distance),c)
        capture=Capture(target_iq(c,distance),np.arange(4,dtype=np.int64),np.zeros(4),np.zeros((4,3)),1,'synthetic',True)
        with tempfile.TemporaryDirectory() as directory:
            writer=SessionWriter(directory,'CPU test',c,None,[])
            writer.append(capture,rp,r);writer.close()
            out=writer.path/'reconstructions'/'integration';out.mkdir(parents=True)
            run_job(writer.path,out,validate_settings(dict(nx=16,ny=16)))
            state=json.loads((out/'job.json').read_text())
            self.assertEqual(state['status'],'complete',state.get('error'))
            self.assertEqual(state['used_chirps'],4)
            self.assertTrue((out/'preview.png').is_file())
            with np.load(out/'image.npz') as arrays:
                self.assertEqual(arrays['image'].shape,(16,16))
                self.assertTrue(np.iscomplexobj(arrays['image']))
