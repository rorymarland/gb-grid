/* Listen: a year of the mix as music, or the grid now as a drone. The notes are worked out in
   yearmusic.js and the sound made in gridsynth.js; this is the page around them. */
import G from '/static/js/gb.js';
import { FUEL_NAMES, fuelColour } from '/static/js/charts.js';
import { spokes, drawSpokes } from '/static/js/yearring.js';
import { compose, midiFile, wavFile } from '/static/js/yearmusic.js';
import { yearSynth, droneSynth } from '/static/js/gridsynth.js';

var byId = G.byId, h = G.h, clear = G.clear, num = G.num;
var VOICES = {
  year: [['wind', 'Wind', 'the melody: more wind, higher notes'], ['solar', 'Solar', 'bells, on days sunnier than the last'], ['imports', 'Imports', 'an answering note'],
    ['gas', 'Gas', 'the chords: more gas, brighter'], ['nuclear', 'Nuclear', 'the bass'], ['coal', 'Coal', 'a growl, while there was any'], ['demand', 'Demand', 'the drums, on working days']],
  now: [['hum', 'Frequency', 'the hum, against a perfect 50 Hz'], ['wind', 'Wind', 'rushing air and long notes'], ['solar', 'Solar', 'high bells'],
    ['gas', 'Gas', 'the chord underneath'], ['nuclear', 'Nuclear', 'the bass'], ['imports', 'Imports', 'low plucked notes']]
};
var PLAY = 'M8 5v14l11-7z', STOP = 'M7 6h3.6v12H7zM13.4 6H17v12h-3.6z';
var dayName = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC' });
var state = { mode: 'year', year: null, ring: null, piece: null, byStep: {}, at: 0, playing: false, live: null, off: {}, turn: 0 };
var ctx = null, synth = null, meter = null, wave = null, art = null, feeder = 0, frame = 0;
var canvas = byId('stage'), c = canvas.getContext('2d');

function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function seconds() { return +byId('speed').value; }
function pct(v) { return Math.round(v * 100) + '%'; }
function voiceColour(key) { return key === 'demand' || key === 'hum' ? css('--ink') : fuelColour(key); }

/* ---- the picture ---- */

function size() {
  var box = canvas.getBoundingClientRect(), px = Math.round(Math.max(200, box.width) * Math.min(2, window.devicePixelRatio || 1));
  if (canvas.width !== px) { canvas.width = canvas.height = px; art = null; }
  return px;
}
/* The whole ring once, to copy from on each frame */
function ringArt(px) {
  if (art && art.ring === state.ring && art.theme === css('--page')) return art.canvas;
  var o = document.createElement('canvas'), x = o.getContext('2d');
  o.width = o.height = px;
  drawSpokes(x, state.ring, px / 2, px / 2, px * 0.19, px * 0.445);
  art = { canvas: o, ring: state.ring, theme: css('--page') };
  return o;
}
function drawYear() {
  var px = size(), m = px / 2, ring = state.ring;
  c.clearRect(0, 0, px, px);
  if (!ring) return;
  var step = Math.PI * 2 / ring.length, top = -Math.PI / 2, picture = ringArt(px), head = top + state.at * step;
  c.globalAlpha = 0.26; c.drawImage(picture, 0, 0); c.globalAlpha = 1;
  if (state.at > 0) {
    c.save(); c.beginPath(); c.moveTo(m, m); c.arc(m, m, px, top, head); c.closePath(); c.clip(); c.drawImage(picture, 0, 0); c.restore();
  }
  // The day playing, reaching past the others
  var row = state.byStep[Math.floor(state.at)];
  if (row) {
    var a = top + row.i * step - step * 0.9, b = a + step * 2.8, sum = row.total;
    for (var j = ring.order.length - 1; j >= 0; j--) {
      c.beginPath(); c.moveTo(m, m); c.arc(m, m, px * (0.19 + 0.28 * sum / ring.most), a, b); c.closePath();
      c.fillStyle = fuelColour(ring.order[j]); c.fill(); sum -= row.v[j];
    }
  }
  c.beginPath(); c.arc(m, m, px * 0.19, 0, Math.PI * 2); c.fillStyle = css('--page'); c.fill();
  c.fillStyle = css('--muted'); c.textAlign = 'center'; c.textBaseline = 'middle'; c.font = '500 ' + Math.round(px * 0.022) + 'px "Hanken Grotesk", sans-serif';
  for (var k = 0; k < 12; k++) {
    var mid = (Date.UTC(ring.year, k, 15) - Date.UTC(ring.year, 0, 1)) / 86400000 * step + top;
    c.fillText(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][k], m + Math.cos(mid) * px * 0.478, m + Math.sin(mid) * px * 0.478);
  }
}
/* The mix now as a ring whose edge moves with the sound */
function drawNow() {
  var px = size(), m = px / 2, live = state.live;
  c.clearRect(0, 0, px, px);
  if (!live) return;
  if (meter && wave) meter.getFloatTimeDomainData(wave);
  var from = -Math.PI / 2, order = live.sources.filter(function (x) { return x.gw > 0; }), total = order.reduce(function (a, x) { return a + x.gw; }, 0) || 1;
  order.forEach(function (x) {
    var to = from + Math.PI * 2 * x.gw / total, n = Math.max(2, Math.ceil((to - from) * 60));
    c.beginPath();
    for (var i = 0; i <= n; i++) {
      var a = from + (to - from) * i / n, turn = (a + Math.PI / 2) / (Math.PI * 2);
      // Mirrored, so the two ends of the wave meet at the top
      var v = state.playing && wave ? wave[Math.floor((1 - Math.abs(turn * 2 - 1)) * 700)] : 0;
      var r = px * (0.37 + 0.075 * Math.tanh(v * 1.6));
      c.lineTo(m + Math.cos(a) * r, m + Math.sin(a) * r);
    }
    c.arc(m, m, px * 0.19, to, from, true); c.closePath(); c.fillStyle = fuelColour(x.key); c.fill();
    from = to;
  });
}
function draw() { if (state.mode === 'year') drawYear(); else drawNow(); }

/* ---- the words ---- */

function describe() {
  if (state.mode === 'now') {
    var live = state.live;
    if (!live) { byId('when').textContent = 'Waiting for the grid…'; byId('what').textContent = ''; return; }
    var f = live.frequency && live.frequency.hz, top = live.sources.slice().sort(function (a, b) { return b.gw - a.gw; }).slice(0, 3);
    byId('when').textContent = num(f) ? f.toFixed(2) + ' Hz' : 'The grid now';
    var gap = num(f) ? Math.abs(f - 50) * 4 : 0;
    byId('what').textContent = top.map(function (x) { return FUEL_NAMES[x.key] + ' ' + Math.round(x.pct) + '%'; }).join(', ') + '. ' +
      (gap >= 0.02 ? 'The hum beats about every ' + (1 / gap < 1.5 ? 'second' : Math.round(1 / gap) + ' seconds') + '.' : num(f) ? 'The hum is almost still.' : '');
    return;
  }
  if (!state.ring) return;
  var step = Math.floor(state.at), row = state.byStep[step];
  byId('when').textContent = dayName.format(new Date(Date.UTC(state.year, 0, 1) + step * 86400000));
  if (!row) { byId('what').textContent = step >= state.piece.played ? 'Still to come.' : 'NESO has no figures for this day.'; return; }
  var shares = state.ring.order.map(function (k, j) { return [k, row.v[j] / row.total]; }).sort(function (a, b) { return b[1] - a[1]; }).slice(0, 3);
  byId('what').textContent = shares.map(function (x) { return FUEL_NAMES[x[0]] + ' ' + pct(x[1]); }).join(', ') + '. ' + Math.round(row.total) + ' GWh used.';
}
function tellSeek() {
  var seek = byId('seek'), v = String(Math.min(Math.floor(state.at), +seek.max));
  if (seek.value !== v) seek.value = v;
  seek.setAttribute('aria-valuetext', byId('when').textContent);
}
function listVoices() {
  var host = clear(byId('voices'));
  VOICES[state.mode].forEach(function (v) {
    var key = state.mode + ':' + v[0], on = !state.off[key];
    var word = h('span', { cls: 'ls-state', text: on ? 'On' : 'Off' });
    var button = h('button', { type: 'button', 'aria-pressed': String(on) }, [h('i', { style: '--voice:' + voiceColour(v[0]) }), h('span', null, [h('b', { text: v[1] }), v[2]]), word]);
    button.addEventListener('click', function () {
      state.off[key] = !state.off[key];
      button.setAttribute('aria-pressed', String(!state.off[key])); word.textContent = state.off[key] ? 'Off' : 'On';
      if (synth) synth.mute(v[0], state.off[key]);
    });
    host.appendChild(h('li', null, button));
  });
}
function mutes(s, mode) { VOICES[mode].forEach(function (v) { if (state.off[mode + ':' + v[0]]) s.mute(v[0], true); }); }

/* ---- playing ---- */

function showPlay() {
  byId('play-icon').setAttribute('d', state.playing ? STOP : PLAY);
  byId('play').setAttribute('aria-label', state.playing ? 'Pause' : 'Play');
}
function halt() {
  if (synth) synth.stop();
  synth = null; state.playing = false;
  clearInterval(feeder); cancelAnimationFrame(frame);
  showPlay();
}
function tick() {
  if (!state.playing) return;
  if (state.mode === 'year') {
    var was = Math.floor(state.at);
    state.at = Math.min(synth.position(), state.piece.played);
    if (Math.floor(state.at) !== was) { describe(); tellSeek(); }
    if (synth.position() >= state.piece.played + 2 / seconds()) { halt(); state.at = 0; describe(); tellSeek(); draw(); return; }
  }
  draw();
  frame = requestAnimationFrame(tick);
}
function play() {
  if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)();
  var ready = ctx.resume();
  if (state.mode === 'year') {
    if (state.at >= state.piece.played) state.at = 0;
    synth = yearSynth(ctx, state.piece, seconds());
    mutes(synth, 'year'); synth.start(Math.floor(state.at));
    feeder = setInterval(function () { if (synth && synth.feed) synth.feed(document.hidden ? 1.6 : 0.3); }, 60);
  } else {
    synth = droneSynth(ctx); mutes(synth, 'now'); tune();
    meter = ctx.createAnalyser(); meter.fftSize = 2048; wave = new Float32Array(2048); synth.out.connect(meter);
  }
  state.playing = true; showPlay();
  frame = requestAnimationFrame(tick);
  return ready;
}
function restart() { if (state.playing) { halt(); play(); } }
function seekTo(step) {
  state.at = Math.max(0, Math.min(step, Math.max(0, state.piece.played - 1)));
  describe(); tellSeek(); draw(); restart();
}

/* ---- the figures ---- */

function loadYear(year) {
  var mine = ++state.turn;
  byId('play').disabled = byId('wav').disabled = byId('midi').disabled = true;
  return fetch('/api/review/days?year=' + year).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }).then(function (daily) {
    if (mine !== state.turn) return;
    if (!daily.days.length) throw new Error('no days');
    state.year = year; state.ring = spokes(daily, year); state.piece = compose(daily, year); state.byStep = {};
    state.ring.rows.forEach(function (r) { state.byStep[r.i] = r; });
    state.at = Math.min(state.at, state.piece.played - 1); art = null;
    byId('seek').max = String(state.piece.played - 1);
    byId('play').disabled = byId('wav').disabled = byId('midi').disabled = false;
    if (state.mode === 'year') { describe(); tellSeek(); draw(); restart(); }
  }).catch(function () {
    if (mine !== state.turn || state.mode !== 'year') return;
    if (state.playing) halt();
    byId('when').textContent = 'No figures for ' + year + ' yet';
    byId('what').textContent = 'The history may still be downloading. Try again in a few minutes.';
  });
}
function tune() {
  if (!synth || !synth.set || !state.live) return;
  var shares = {};
  state.live.sources.forEach(function (x) { shares[x.key] = Math.max(0, x.pct) / 100; });
  synth.set(shares, state.live.frequency && state.live.frequency.hz);
}
function loadLive() {
  return fetch('/api/live').then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }).then(function (d) {
    if (d.sources && d.sources.length) state.live = d;
    G.setLive(state.live ? 'good' : 'warn', state.live ? 'Live' : 'Waiting for the grid');
    if (state.mode === 'now') { byId('play').disabled = !state.live; describe(); tune(); if (!state.playing) draw(); }
  }).catch(function () { G.setLive('bad', 'The dashboard server isn’t answering'); });
}

function setMode(mode) {
  if (mode === state.mode) return;
  halt();
  state.mode = mode;
  byId('mode').querySelectorAll('button').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.mode === mode)); });
  ['year-controls', 'exports', 'how-year'].forEach(function (id) { byId(id).hidden = mode !== 'year'; });
  byId('how-now').hidden = mode !== 'now';
  byId('note').textContent = '';
  canvas.setAttribute('aria-label', mode === 'year' ? 'The year as a ring with a spoke for each day' : 'The mix now, as a ring');
  byId('play').disabled = mode === 'year' ? !state.piece : !state.live;
  listVoices(); describe(); draw();
}

/* ---- saving ---- */

function save(data, type, name) {
  var url = URL.createObjectURL(new Blob([data], { type: type })), a = h('a', { href: url, download: name });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
  byId('note').textContent = 'Saved as ' + name + '.';
}
function heard() { return VOICES.year.map(function (v) { return v[0]; }).filter(function (v) { return !state.off['year:' + v]; }); }

byId('midi').addEventListener('click', function () { save(midiFile(state.piece, seconds(), heard()), 'audio/midi', 'gb-grid-' + state.year + '.mid'); });
byId('wav').addEventListener('click', function () {
  var button = byId('wav'), rate = 44100, year = state.year, length = state.piece.played * seconds() + 5;
  button.disabled = true; byId('note').textContent = 'Making the recording. This can take a minute…';
  var offline = new OfflineAudioContext(2, Math.ceil(length * rate), rate), s = yearSynth(offline, state.piece, seconds());
  VOICES.year.forEach(function (v) { if (state.off['year:' + v[0]]) s.mute(v[0], true); });
  s.start(0, true);
  offline.startRendering().then(function (audio) {
    save(wavFile(audio.getChannelData(0), audio.getChannelData(1), rate), 'audio/wav', 'gb-grid-' + year + '.wav');
  }).catch(function () { byId('note').textContent = 'This browser couldn’t make the recording. The MIDI file may still work.'; })
    .then(function () { button.disabled = !state.piece; });
});

/* ---- wiring ---- */

byId('play').addEventListener('click', function () { if (state.playing) { halt(); draw(); } else play(); });
byId('mode').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) setMode(b.dataset.mode); });
byId('seek').addEventListener('input', function () { seekTo(+byId('seek').value); });
byId('speed').addEventListener('change', restart);
byId('year').addEventListener('change', function () { loadYear(+byId('year').value); });
canvas.addEventListener('click', function (e) {
  if (state.mode !== 'year' || !state.ring) return;
  var box = canvas.getBoundingClientRect(), x = e.clientX - box.left - box.width / 2, y = e.clientY - box.top - box.height / 2;
  if (Math.hypot(x, y) < box.width * 0.17) return;
  seekTo(Math.floor(((Math.atan2(y, x) + Math.PI / 2 + Math.PI * 2) % (Math.PI * 2)) / (Math.PI * 2) * state.ring.length));
});
window.addEventListener('gb:width', function () { size(); draw(); });
window.addEventListener('resize', function () { size(); draw(); });
new MutationObserver(function () { art = null; listVoices(); draw(); }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

listVoices();
fetch('/api/review').then(function (r) { return r.json(); }).then(function (d) {
  var select = byId('year'), wanted = +new URLSearchParams(location.search).get('year');
  // Early in January the new year has too little to play
  var years = (d.years || []).slice(), pick = years.indexOf(wanted) >= 0 ? wanted : d.year;
  years.forEach(function (y) { select.appendChild(h('option', { value: String(y), text: String(y), selected: y === pick ? '' : null })); });
  if (!pick) throw new Error('no years');
  return loadYear(pick);
}).catch(function () { byId('when').textContent = 'No history yet'; byId('what').textContent = 'It’s still downloading from NESO. The grid now is ready to play.'; });
loadLive(); setInterval(loadLive, 15000);
window.addEventListener('pagehide', function () { if (state.playing) halt(); });
