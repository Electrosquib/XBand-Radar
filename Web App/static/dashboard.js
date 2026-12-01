'use strict';
const $ = id => document.getElementById(id);
const page = document.body.dataset.page;
const fixNames = {0:'No fix',1:'Standalone',2:'DGPS',4:'RTK fixed',5:'RTK float',6:'Estimated'};
let config = null, lastStatus = null, lastFrame = null, reviewSession = null, legacyFrame = null;
let waterfall = [], lastJobImage = '', navAfter = 0;
let runtimeConfigured = false;
const configKeys = ['mode','rx_gain_db','chirps_per_capture','max_range_m','phaser_uri','sdr_uri','sample_rate_hz','rx_lo_hz','rf_start_hz','bandwidth_hz','ramp_time_us','idle_time_us','tx_gain_db','tone_hz','raw_beat_sign','fft_oversample','heading_deg','tilt_deg','nav_latency_s','nav_time_uncertainty_s','max_nav_gap_s'];
const stringKeys = new Set(['mode','phaser_uri','sdr_uri']);
function put(id, text) { if ($(id)) $(id).textContent = text; }
function showError(error) { $('error').textContent = error.message || String(error); $('error').hidden = false; }
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status})`);
  return result;
}
function action(id, fn) {
  if (!$(id)) return;
  $(id).addEventListener('click', async () => {
    $(id).disabled = true;
    try { await fn(); $('error').hidden = true; await poll(); } catch (error) { showError(error); }
    finally { $(id).disabled = false; if (lastStatus) renderStatus(lastStatus); }
  });
}
function fillConfig(value) {
  config = value;
  if (!$('config-json')) return;
  $('config-json').value = JSON.stringify(value, null, 2);
  for (const key of configKeys) $('cfg-'+key).value = value[key];
  for(let i=0;i<3;i++) $('lever-'+i).value=value.lever_arm_m[i];
}
function setDisabled(id, value) { if ($(id)) $(id).disabled = value; }
function renderStatus(s) {
  // Older mutation endpoints returned radar-only snapshots. Keep the last
  // known summaries until the authoritative /api/status poll refreshes them.
  s = {...lastStatus, ...s,
    job: s.job || lastStatus?.job || {status:'unknown'},
    bridge: s.bridge || lastStatus?.bridge || {running:false,exit_code:null},
    runtime: s.runtime || lastStatus?.runtime};
  lastStatus = s;
  if(page === 'imaging' && s.runtime && !runtimeConfigured){
    runtimeConfigured = true;
    const bits = s.runtime.python_bits, pixels = s.runtime.recommended_image_pixels;
    for(const axis of ['nx','ny']){ $('image-'+axis).value=pixels; $('image-'+axis).max=bits===32?512:1024; }
    for(const option of $('image-engine').options) option.disabled=option.value==='torchbp' && bits===32;
  }
  put('state', s.state.toUpperCase()); $('state').classList.toggle('recording',s.state === 'recording');
  put('sidebar-mode',`${s.config.mode.toUpperCase()} · ${s.state}${s.runtime ? ' · '+s.runtime.python_bits+' bit' : ''}`);
  put('source-label',s.config.mode === 'hardware' ? 'LIVE HARDWARE' : s.config.mode.toUpperCase());
  put('rate',s.chirps_per_second.toFixed(1));
  put('saved',s.saved_chirps == null ? '—' : s.saved_chirps.toLocaleString());
  put('session-id',s.session_id || 'No active recording');
  put('disk',(s.free_bytes/2**30).toFixed(1)+' GiB');
  put('nav-age',s.gnss_age_s == null ? '—' : s.gnss_age_s.toFixed(2)+' s');
  put('fix-status',s.gnss ? (fixNames[s.gnss.gps_qual] || 'Unknown fix') : 'Waiting for positioning');
  const idle = ['disconnected','error'].includes(s.state), busy = ['queued','running','unknown'].includes(s.job.status);
  setDisabled('connect',!idle || busy); setDisabled('disconnect',idle);
  setDisabled('config-fields',!idle || busy);
  setDisabled('record',s.state !== 'preview' || !!s.phase_test || s.config.mode === 'replay' || busy);
  setDisabled('stop',s.state !== 'recording' && !s.phase_test);
  setDisabled('qualify',s.state !== 'preview' || !!s.phase_test || s.config.mode === 'replay' || busy);
  put('capture-note',s.config.mode === 'hardware' ? 'Complex IQ and both RX channels are preserved. RF phase convention, ADC timing and GNSS trajectory require hardware validation.' : s.config.mode === 'replay' ? 'Read-only replay. Recorded timestamps and radio settings are preserved.' : 'SIMULATED DATA · two synthetic reflectors. Set simulator_speed_m_s to 0 for a stationary phase test.');
  put('motion-note',`Spatial sampling speed bound: ${s.conservative_speed_limit_m_s.toFixed(3)} m/s using the largest recent chirp gap (${(1000*s.maximum_chirp_gap_s).toFixed(1)} ms) and λ/4 spacing. GNSS timing and trajectory error can impose a lower limit.`);
  if (s.phase_test) put('phase-result',`Measuring · ${s.phase_test.remaining_s.toFixed(0)} s remaining. Keep the assembly stationary.`);
  else if (s.qualification) {
    const q=s.qualification;
    put('phase-result',`${q.passed ? 'RF stability passed' : 'RF stability failed'} · RMS ${q.phase_rms_deg.toFixed(2)}° · drift ${q.drift_deg.toFixed(2)}° · SNR ${q.median_snr_db.toFixed(1)} dB${q.clipped ? ' · ADC CLIPPING' : ''}. Timing and trajectory remain unverified.`);
  } else put('phase-result','Not measured in this connection.');
  if (s.error) showError(new Error(s.error));
  put('bridge-state',s.bridge.running ? 'Running' : s.bridge.exit_code == null ? 'Stopped' : `Exited (${s.bridge.exit_code})`);
  setDisabled('bridge-start',s.bridge.running); setDisabled('bridge-stop',!s.bridge.running);
  if (s.gnss) {
    const g=s.gnss;
    put('gnss-fix',fixNames[g.gps_qual] || 'Unknown'); put('gnss-sats',`${g.num_sats ?? '—'} satellites · HDOP ${g.hdop ?? '—'}`);
    put('correction-age',g.data_age == null ? '—' : g.data_age+' s'); put('altitude',g.alt == null ? '—' : g.alt.toFixed(3)+' m');
    put('gnss-detail',JSON.stringify(g,null,2));
  }
  if (page === 'imaging') renderJob(s.job);
}
async function poll() { const state=await api('/api/status'); if (!config) fillConfig(state.config); renderStatus(state); }
function surface(canvas) {
  if (!canvas) return null;
  const dpr=window.devicePixelRatio || 1, box=canvas.getBoundingClientRect();
  canvas.width=Math.max(1,Math.round(box.width*dpr)); canvas.height=Math.max(1,Math.round(box.height*dpr));
  const ctx=canvas.getContext('2d'); ctx.scale(dpr,dpr); ctx.clearRect(0,0,box.width,box.height);
  return {ctx,w:box.width,h:box.height};
}
function scales() {
  const lo=Number($('db-min')?.value ?? -20),hi=Number($('db-max')?.value ?? 80);
  return [Number.isFinite(lo) ? lo : -20,Number.isFinite(hi) && hi>lo ? hi : lo+1];
}
function axes(s, xmin,xmax,ymin,ymax,xlabel,ylabel) {
  const {ctx,w,h}=s, l=58,r=14,t=16,b=40,pw=w-l-r,ph=h-t-b;
  ctx.font='11px system-ui';ctx.lineWidth=1;ctx.fillStyle='#9eb2cc';
  for(let i=0;i<=4;i++){
    let y=t+ph*i/4;ctx.strokeStyle='#253a54';ctx.beginPath();ctx.moveTo(l,y);ctx.lineTo(w-r,y);ctx.stroke();
    ctx.textAlign='right';ctx.fillText((ymax-(ymax-ymin)*i/4).toFixed(1),l-8,y+4);
    let x=l+pw*i/4;ctx.beginPath();ctx.moveTo(x,t);ctx.lineTo(x,h-b);ctx.stroke();
    ctx.textAlign='center';ctx.fillText((xmin+(xmax-xmin)*i/4).toFixed(1),x,h-b+17);
  }
  ctx.fillText(xlabel,l+pw/2,h-3);ctx.save();ctx.translate(12,t+ph/2);ctx.rotate(-Math.PI/2);ctx.fillText(ylabel,0,0);ctx.restore();
  return {l,r,t,b,pw,ph};
}
function drawProfile(frame, canvas=$('profile')) {
  if (!canvas) return;
  const s=surface(canvas),[lo,hi]=scales(),x=frame?.ranges_m || frame?.axis || [0,10];
  const a=axes(s,x[0],x[x.length-1] || 10,lo,hi,frame?.axis_units === 'bin' ? 'Range bin (distance unknown)' : 'Range (m)','Magnitude (dB)');
  if (!frame?.db) return;
  const traces=Array.isArray(frame.db[0]) ? frame.db : [frame.db];
  s.ctx.save();s.ctx.beginPath();s.ctx.rect(a.l,a.t,a.pw,a.ph);s.ctx.clip();
  traces.forEach((trace,k)=>{
    s.ctx.strokeStyle=k ? '#6ee7e0' : '#65baff';s.ctx.lineWidth=1.5;s.ctx.beginPath();
    trace.forEach((y,i)=>{let px=a.l+i/(trace.length-1)*a.pw,py=a.t+(hi-y)/(hi-lo)*a.ph;i?s.ctx.lineTo(px,py):s.ctx.moveTo(px,py);});s.ctx.stroke();
  });s.ctx.restore();
}
function color(v) {
  const stops=[[8,20,39],[17,65,112],[23,129,170],[79,207,211],[212,246,232]];
  v=Math.max(0,Math.min(.999999,v))*4;const k=Math.floor(v),f=v-k;
  return stops[k].map((c,i)=>Math.round(c*(1-f)+stops[k+1][i]*f));
}
function drawWaterfall() {
  if (!$('waterfall')) return;
  const s=surface($('waterfall')),[lo,hi]=scales(),ranges=lastFrame?.ranges_m || [0,10];
  const a=axes(s,ranges[0],ranges[ranges.length-1],0,waterfall.length,'Range (m)','Preview frames (newest at top)');
  if (!waterfall.length) return;
  const width=waterfall[0].length,temp=document.createElement('canvas');temp.width=width;temp.height=waterfall.length;
  const ctx=temp.getContext('2d'),pixels=ctx.createImageData(width,waterfall.length);
  waterfall.forEach((row,j)=>row.forEach((v,i)=>{const c=color((v-lo)/(hi-lo)),p=(j*width+i)*4;pixels.data[p]=c[0];pixels.data[p+1]=c[1];pixels.data[p+2]=c[2];pixels.data[p+3]=255;}));
  ctx.putImageData(pixels,0,0);s.ctx.drawImage(temp,a.l,a.t,a.pw,a.ph);
}
function drawTrajectory(points=[]) {
  if (!$('trajectory')) return;
  const s=surface($('trajectory'));let xmin=-.5,xmax=.5,ymin=-.5,ymax=.5;
  if(points.length){xmin=Math.min(...points.map(p=>p[0]))-.25;xmax=Math.max(...points.map(p=>p[0]))+.25;ymin=Math.min(...points.map(p=>p[1]))-.25;ymax=Math.max(...points.map(p=>p[1]))+.25;}
  const a=axes(s,xmin,xmax,ymin,ymax,'East (m)','North (m)');s.ctx.strokeStyle='#6ee7e0';s.ctx.lineWidth=2;s.ctx.beginPath();
  points.forEach((p,i)=>{const x=a.l+(p[0]-xmin)/(xmax-xmin)*a.pw,y=a.t+(ymax-p[1])/(ymax-ymin)*a.ph;i?s.ctx.lineTo(x,y):s.ctx.moveTo(x,y);});s.ctx.stroke();
  if(points.length){const p=points[points.length-1];s.ctx.fillStyle='#65baff';s.ctx.beginPath();s.ctx.arc(a.l+(p[0]-xmin)/(xmax-xmin)*a.pw,a.t+(ymax-p[1])/(ymax-ymin)*a.ph,4,0,2*Math.PI);s.ctx.fill();}
}
function redraw(){drawProfile(lastFrame);drawWaterfall();drawTrajectory(lastFrame?.trajectory);if(legacyFrame)drawProfile(legacyFrame,$('legacy-profile'));}
for(const id of ['db-min','db-max']) $(id)?.addEventListener('input',redraw);
window.addEventListener('resize',redraw);
action('connect',()=>api('/api/device/connect',{}));
action('disconnect',()=>api('/api/device/disconnect',{}));
action('record',()=>api('/api/acquisition/start',{name:$('scan-name').value}));
action('stop',()=>api('/api/acquisition/stop',{}));
action('qualify',()=>api('/api/phase-test',{range_m:Number($('reflector-range').value),duration_s:Number($('test-duration').value),channel:Number($('test-channel').value)}));
action('bridge-start',()=>api('/api/gnss/bridge/start',{}));action('bridge-stop',()=>api('/api/gnss/bridge/stop',{}));
if(page==='collection'){
  for(const key of configKeys) $('cfg-'+key).addEventListener('change',()=>{
    try {const value=JSON.parse($('config-json').value);value[key]=stringKeys.has(key)?$('cfg-'+key).value:Number($('cfg-'+key).value);$('config-json').value=JSON.stringify(value,null,2);}catch(error){showError(error);}
  });
  for(let i=0;i<3;i++) $('lever-'+i).addEventListener('change',()=>{try{const value=JSON.parse($('config-json').value);value.lever_arm_m[i]=Number($('lever-'+i).value);$('config-json').value=JSON.stringify(value,null,2);}catch(error){showError(error);}});
  $('config-json').addEventListener('change',()=>{try{fillConfig(JSON.parse($('config-json').value));}catch(error){showError(error);}});
  $('config-form').addEventListener('submit',async event=>{
    event.preventDefault();try {const value=JSON.parse($('config-json').value);const s=await api('/api/device/configure',value);fillConfig(s.config);await poll();$('error').hidden=true;}catch(error){showError(error);}
  });
  const events=new EventSource('/api/events');
  events.onmessage=event=>{try{lastFrame=JSON.parse(event.data);if(waterfall[0]?.length!==lastFrame.db[0].length)waterfall=[];waterfall.unshift(lastFrame.db[0]);waterfall=waterfall.slice(0,160);redraw();if(lastFrame.clipped)showError(new Error('ADC clipping detected. Stop and reduce RX gain before continuing.'));}catch(error){showError(error);}};
  events.onerror=()=>put('capture-note','Preview connection interrupted; reconnecting. Recording continues on the server.');
}
function option(select,value,label){const el=document.createElement('option');el.value=value;el.textContent=label;select.append(el);}
async function loadSessions(){
  const data=await api('/api/sessions');
  if(page==='review'){
    $('sessions').replaceChildren();
    if(!data.sessions.length) put('sessions','No sessions yet. Record a scan from Collection.');
    data.sessions.forEach(session=>{
      const row=document.createElement('div');row.className='session-row';const text=document.createElement('div'),title=document.createElement('strong'),sub=document.createElement('small'),button=document.createElement('button');
      title.textContent=session.name;sub.textContent=`${session.config.mode.toUpperCase()} · ${session.status} · ${session.chirps.toLocaleString()} chirps · ${new Date(session.created_utc).toLocaleString()}`;
      text.append(title,sub);button.textContent='Inspect';button.className='secondary';button.onclick=()=>inspectSession(session.id).catch(showError);row.append(text,button);$('sessions').append(row);
    });
    $('legacy-select').replaceChildren();option($('legacy-select'),'','Select a file');data.legacy.forEach(name=>option($('legacy-select'),name,name));
  }
  if(page==='imaging'){
    const selected=$('image-session').value;$('image-session').replaceChildren();
    data.sessions.filter(s=>s.status!=='recording'&&s.chunks>0).forEach(s=>option($('image-session'),s.id,`${s.name} · ${s.config.mode} · ${s.chirps} chirps`));
    if([...$('image-session').options].some(o=>o.value===selected))$('image-session').value=selected;
  }
}
async function inspectSession(id){
  reviewSession=await api('/api/sessions/'+encodeURIComponent(id));const m=reviewSession.metadata;
  $('review-detail').hidden=false;$('download-session').hidden=false;put('review-title',m.name);put('metadata',JSON.stringify(m,null,2));
  put('review-quality',`${m.config.mode.toUpperCase()} · ${m.status} · RF stability ${m.phase_qualification?.passed?'passed':'unverified / failed'} · trajectory accuracy ${m.trajectory_accuracy_verified?'verified':'unverified'}. ${m.error||''}`);
  $('download-session').href=`/api/sessions/${id}/download`;$('review-chunk').max=Math.max(0,m.chunks-1);$('review-chunk').value=0;$('review-chirp').value=0;
  $('session-files').replaceChildren();reviewSession.files.forEach(file=>{const a=document.createElement('a');a.textContent=file;a.href=`/api/sessions/${id}/files/${file.split('/').map(encodeURIComponent).join('/')}?download=1`;$('session-files').append(a);});
  if(m.chunks)await loadSavedProfile();
}
async function loadSavedProfile(){if(!reviewSession)return;const id=reviewSession.metadata.id;lastFrame=await api(`/api/sessions/${id}/profile?chunk=${Number($('review-chunk').value)}&chirp=${Number($('review-chirp').value)}`);drawProfile(lastFrame);}
action('refresh-sessions',loadSessions);action('load-profile',loadSavedProfile);
action('replay',async()=>{
  if(!reviewSession)return;const source=reviewSession.metadata.config,defaults=(await api('/api/status')).config;
  const value=Object.fromEntries(Object.keys(defaults).map(key=>[key,source[key]??defaults[key]]));value.mode='replay';value.replay_session=reviewSession.metadata.id;
  await api('/api/device/configure',value);window.location.href='/data-collection';
});
$('legacy-select')?.addEventListener('change',async()=>{
  if(!$('legacy-select').value)return;try{const value=await api('/api/legacy/'+encodeURIComponent($('legacy-select').value));const {db,axis,...details}=value;put('legacy-detail',JSON.stringify(details,null,2));$('legacy-download').hidden=false;$('legacy-download').href='/api/legacy/'+encodeURIComponent(value.name)+'?download=1';legacyFrame=value.db?value:null;$('legacy-profile').hidden=!legacyFrame;if(legacyFrame)drawProfile(legacyFrame,$('legacy-profile'));}catch(error){showError(error);}
});
async function loadFixes(){
  const rows=await api('/api/gnss?after='+navAfter+'&limit=100');
  rows.forEach(row=>{navAfter=Math.max(navAfter,row.id);const tr=document.createElement('tr');for(const key of ['id','timestamp','lat','lon','gps_qual','num_sats','hdop','alt','geo_sep','data_age']){const td=document.createElement('td');td.textContent=key==='gps_qual'?(fixNames[row[key]]||row[key]):row[key]??'—';tr.append(td);}$('gnss-rows').prepend(tr);});
  while($('gnss-rows').children.length>100)$('gnss-rows').lastChild.remove();
}
function renderJob(job){
  put('job-state',job.status.toUpperCase());$('job-progress').value=job.progress||0;
  const engine=job.engine || lastStatus?.runtime?.default_imaging_engine || 'auto';
  put('job-detail',job.error || `${engine.toUpperCase()} CPU · ${job.used_chirps??0} chirps used · ${job.excluded_chirps??0} excluded${job.status==='running'?' · processing':''}`);
  setDisabled('run-image',['running','queued','unknown'].includes(job.status)||lastStatus?.state!=='disconnected');
  setDisabled('cancel-image',!['running','queued'].includes(job.status));
  if(job.status==='complete' && job.id!==lastJobImage){lastJobImage=job.id;const base=`/api/sessions/${job.session_id}/files/reconstructions/${job.id}/`;
    $('image-result').src=base+'preview.png';$('image-result').hidden=false;$('job-links').replaceChildren();
    for(const [file,label] of [['image.npz','Complex image + axes'],['preview.png','Download PNG'],['job.json','Processing metadata']]){const a=document.createElement('a');a.href=base+file+'?download=1';a.textContent=label;a.className='button secondary';$('job-links').append(a);}
  }
}
$('imaging-form')?.addEventListener('submit',async event=>{
  event.preventDefault();try{const settings={};for(const key of ['channel','x_min','x_max','y_min','y_max','nx','ny','plane_height_m','range_min_m','range_max_m','first_chirp','last_chirp'])settings[key]=Number($('image-'+key).value);settings.allow_unverified=$('allow-unverified').checked;
    settings.engine=$('image-engine').value;
    renderJob(await api('/api/jobs',{session_id:$('image-session').value,settings}));$('error').hidden=true;
  }catch(error){showError(error);}
});
action('cancel-image',()=>api('/api/jobs/cancel',{}));
(async()=>{
  try{await poll();redraw();if(['review','imaging'].includes(page))await loadSessions();if(page==='gnss')await loadFixes();}catch(error){showError(error);}
  // Schedule after completion so a slow connection never creates overlapping polls.
  async function refresh(){try{await poll();if(page==='gnss')await loadFixes();}catch(error){showError(error);}setTimeout(refresh,1000);}setTimeout(refresh,1000);
})();
