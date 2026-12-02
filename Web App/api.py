"""Local radar dashboard. Importing this module never starts hardware or BLE."""
import atexit
from contextlib import closing
import csv
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tarfile
import time
import numpy as np
from flask import Flask, Response, jsonify, render_template, request, send_file

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from radar.service import RadarService
from radar.imaging import ImagingJobs
from radar.runtime import capabilities
from radar.storage import safe_session, session_list
from radar.gnss_config import load_gnss_config


def create_app(data_root=None):
    app = Flask(__name__, template_folder=str(ROOT / 'Web App/templates'), static_folder=str(ROOT / 'Web App/static'))
    app.config['MAX_CONTENT_LENGTH'] = 128 * 1024
    data_root = Path(data_root or os.environ.get('RADAR_DATA_DIR', ROOT / 'Data')).resolve()
    service = RadarService(data_root)
    jobs = ImagingJobs(data_root, service)
    service.jobs = jobs
    app.extensions['radar'] = service
    app.extensions['imaging'] = jobs
    bridge = {'process': None}
    db_path = data_root / 'navigation.sqlite3'
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS navigation (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        service.nav.sequence = db.execute('SELECT COALESCE(MAX(id),0) FROM navigation').fetchone()[0]

    def stop_bridge():
        process = bridge['process']
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        bridge['process'] = None

    cleanup_state = {'done': False}

    def cleanup():
        if cleanup_state['done']:
            return
        cleanup_state['done'] = True
        atexit.unregister(cleanup)
        try:
            jobs.cancel()
        finally:
            service.shutdown()
            stop_bridge()

    atexit.register(cleanup)
    app.extensions['cleanup'] = cleanup

    def dashboard_status(state=None):
        """Every dashboard state response includes the same service summaries."""
        state = dict(service.status() if state is None else state)
        state['runtime'] = capabilities()
        process = bridge['process']
        state['bridge'] = {'running': bool(process and process.poll() is None),
                           'exit_code': process.poll() if process else None}
        state['job'] = jobs.status()
        return state

    @app.context_processor
    def asset_versions():
        # Updated Pi files must not be paired with a cached older dashboard.
        assets = ROOT / 'Web App/static'
        version = max((assets / name).stat().st_mtime_ns
                      for name in ('dashboard.js', 'styles.css'))
        return {'asset_version': version}

    def json_body():
        body = request.get_json()
        if body is None:
            return {}
        if not isinstance(body, dict):
            raise ValueError('Request body must be a JSON object')
        return body

    @app.errorhandler(ValueError)
    def bad_input(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(TimeoutError)
    def pending(error):
        return jsonify(error=str(error)), 503

    @app.errorhandler(RuntimeError)
    def conflict(error):
        return jsonify(error=str(error)), 409

    @app.get('/')
    @app.get('/data-collection')
    def collection():
        return render_template('data-collection.html')

    @app.get('/data-review')
    def review():
        return render_template('data-review.html')

    @app.get('/gnss')
    def gnss_page():
        return render_template('gnss.html')

    @app.get('/backprojection')
    def backprojection():
        return render_template('backprojection.html')

    @app.get('/test')
    @app.get('/api')
    def health():
        return jsonify(message='Radar API running')

    @app.get('/api/status')
    def status():
        return jsonify(dashboard_status())

    @app.post('/api/device/<action>')
    def device_command(action):
        if action not in ('connect', 'disconnect', 'configure'):
            raise ValueError('Unknown device action')
        body = json_body()
        state = service.command(action, **({'config': body} if action == 'configure' else {}))
        return jsonify(dashboard_status(state))

    @app.post('/api/acquisition/<action>')
    def acquisition(action):
        body = json_body()
        if action == 'start':
            result = service.command('record', name=body.get('name', ''))
        elif action == 'stop':
            result = service.command('stop')
        else:
            raise ValueError('Unknown acquisition action')
        return jsonify(dashboard_status(result))

    @app.post('/api/phase-test')
    def phase_test():
        body = json_body()
        state = service.command('qualify', range_m=body.get('range_m', 4),
                                duration_s=body.get('duration_s', 30), channel=body.get('channel', 0))
        return jsonify(dashboard_status(state))

    @app.get('/api/events')
    def events():
        def generate():
            last = -1
            while True:
                with service.lock:
                    frame = service.preview
                if frame and frame['sequence'] != last:
                    last = frame['sequence']
                    yield 'data: ' + json.dumps(frame, allow_nan=False) + '\n\n'
                else:
                    yield ': heartbeat\n\n'
                time.sleep(.2)
        return Response(generate(), mimetype='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.route('/api/gnss', methods=['GET', 'POST'])
    def gnss():
        if request.method == 'POST':
            body = json_body()
            with service.nav.lock:
                row = service.nav.add(body)
                with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
                    db.execute('INSERT INTO navigation(id,payload) VALUES (?,?)', (row['id'], json.dumps(row, allow_nan=False)))
            return jsonify(success=True, data=row)
        after = request.args.get('after', type=int)
        limit = max(1, min(request.args.get('limit', 100, type=int), 500))
        with closing(sqlite3.connect(db_path)) as db:
            if after is None:
                rows = db.execute('SELECT payload FROM navigation ORDER BY id DESC LIMIT ?', (limit,)).fetchall()[::-1]
            else:
                rows = db.execute('SELECT payload FROM navigation WHERE id>? ORDER BY id LIMIT ?', (after, limit)).fetchall()
        return jsonify([json.loads(row[0]) for row in rows])

    @app.post('/api/gnss/bridge/<action>')
    def bridge_command(action):
        if action == 'stop':
            stop_bridge()
        elif action == 'start':
            if bridge['process'] and bridge['process'].poll() is None:
                raise ValueError('Positioning bridge already running')
            settings = load_gnss_config(data_root)
            env = dict(os.environ, RADAR_DATA_DIR=str(data_root),
                       RADAR_GNSS_PORT=settings['port'], RADAR_GNSS_BAUD=str(settings['baud']),
                       RADAR_GNSS_GGA_HZ=str(settings['gga_hz']),
                       RADAR_GNSS_BASE_ADDRESS=settings['base_address'],
                       RADAR_API_URI='http://127.0.0.1:' + str(app.config.get('RADAR_PORT', 5000)) + '/api/gnss')
            bridge['process'] = subprocess.Popen([sys.executable, str(ROOT / 'Positioning/Rover/RTCMBridge.py')], env=env)
        else:
            raise ValueError('Unknown bridge action')
        return jsonify(success=True)

    @app.get('/api/sessions')
    def sessions():
        return jsonify(sessions=session_list(data_root), legacy=[p.name for p in sorted(data_root.iterdir()) if p.suffix in ('.npz', '.csv')])

    @app.get('/api/sessions/<session_id>')
    def session_detail(session_id):
        path = safe_session(data_root, session_id)
        metadata = json.loads((path / 'metadata.json').read_text())
        return jsonify(metadata=metadata, files=[str(p.relative_to(path)) for p in sorted(path.rglob('*')) if p.is_file() and p.suffix != '.partial' and not p.is_symlink()])

    @app.get('/api/sessions/<session_id>/profile')
    def saved_profile(session_id):
        path = safe_session(data_root, session_id)
        chunk = max(0, request.args.get('chunk', 0, type=int))
        files = sorted(path.glob('chunk_*.npz'))
        if chunk >= len(files):
            raise ValueError('Chunk does not exist')
        with np.load(files[chunk], allow_pickle=False) as a:
            index = min(max(0, request.args.get('chirp', 0, type=int)), len(a['profiles'])-1)
            rp = a['profiles'][index]
            return jsonify(ranges_m=a['ranges_m'].tolist(), db=(20*np.log10(np.maximum(abs(rp), 1e-12))).tolist(), phase_rad=np.angle(rp).tolist(), chunk=chunk, chirp=index)

    @app.get('/api/sessions/<session_id>/files/<path:filename>')
    def session_file(session_id, filename):
        parent = safe_session(data_root, session_id)
        path = (parent / filename).resolve()
        if parent not in path.parents or not path.is_file() or path.suffix == '.partial':
            raise ValueError('File not found')
        return send_file(path, as_attachment=request.args.get('download') == '1')

    @app.get('/api/sessions/<session_id>/download')
    def download_session(session_id):
        path = safe_session(data_root, session_id)
        meta = json.loads((path / 'metadata.json').read_text())
        if meta['status'] == 'recording' or jobs.running:
            raise ValueError('Stop recording/reconstruction before downloading the complete session')
        def archive():
            for file in sorted(path.rglob('*')):
                if not file.is_file() or file.is_symlink() or file.suffix == '.partial':
                    continue
                info = tarfile.TarInfo(session_id + '/' + str(file.relative_to(path)))
                info.size, info.mtime, info.mode = file.stat().st_size, int(file.stat().st_mtime), 0o644
                yield info.tobuf(format=tarfile.PAX_FORMAT)
                with file.open('rb') as f:
                    while True:
                        block = f.read(1024*1024)
                        if not block:
                            break
                        yield block
                yield b'\0' * (-info.size % 512)
            yield b'\0' * 1024
        return Response(archive(), mimetype='application/x-tar', headers={'Content-Disposition': f'attachment; filename="{session_id}.tar"'})

    @app.get('/api/legacy/<filename>')
    def legacy(filename):
        path = (data_root / filename).resolve()
        if path.parent != data_root or not path.is_file() or path.suffix not in ('.csv', '.npz'):
            raise ValueError('Legacy file not found')
        if request.args.get('download') == '1':
            return send_file(path, as_attachment=True)
        result = {'name': filename, 'warning': 'Legacy data: missing metadata is unknown; no inferred trajectory or phase qualification.'}
        if path.suffix == '.npz':
            with np.load(path, allow_pickle=False) as a:
                result['fields'] = {k: {'shape': a[k].shape, 'dtype': str(a[k].dtype)} for k in a.files}
                if 'profiles' in a:
                    rp = a['profiles']
                    if rp.ndim == 2 and np.iscomplexobj(rp):
                        result['db'] = (20*np.log10(np.maximum(abs(rp[0]), 1e-12))).tolist()
                        result['axis'] = a['ranges_m'].tolist() if 'ranges_m' in a else list(range(rp.shape[1]))
                        result['axis_units'] = 'm' if 'ranges_m' in a else 'bin'
        else:
            with path.open(newline='') as f:
                reader = csv.DictReader(f)
                result['columns'] = reader.fieldnames
                row = next(reader, None)
                if row:
                    bins = []
                    for key in row:
                        match = re.fullmatch(r'bin_(\d+)_real', key)
                        if match:
                            bins.append(int(match.group(1)))
                    bins.sort()
                    if bins and all(f'bin_{j}_imag' in row for j in bins):
                        rp = np.array([complex(float(row[f'bin_{j}_real']), float(row[f'bin_{j}_imag'])) for j in bins])
                        result.update(db=(20*np.log10(np.maximum(abs(rp), 1e-12))).tolist(), axis=bins, axis_units='bin')
        return jsonify(result)

    @app.route('/api/jobs', methods=['GET', 'POST'])
    def imaging_jobs():
        if request.method == 'GET':
            return jsonify(jobs.status())
        body = json_body()
        return jsonify(jobs.start(body.get('session_id', ''), body.get('settings', {})))

    @app.post('/api/jobs/cancel')
    def cancel_job():
        return jsonify(jobs.cancel())

    return app


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Phaser SAR dashboard')
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=5001)
    args = parser.parse_args()
    app = create_app()
    app.config['RADAR_PORT'] = args.port
    try:
        app.run(host=args.host, port=args.port, debug=False, threaded=True, use_reloader=False)
    finally:
        app.extensions['cleanup']()
