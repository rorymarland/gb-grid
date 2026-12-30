/* The sound for Listen, with the Web Audio API: no samples and nothing to download.
   yearSynth plays a piece from yearmusic.js, in a live context or an offline one (for the WAV);
   droneSynth is the grid now, tuned to its own frequency. */
import { VOICES } from '/static/js/yearmusic.js';

function hz(midi) { return 440 * Math.pow(2, (midi - 69) / 12); }

/* A repeatable noise source, so a saved file sounds like what was played */
function noise(ctx, seconds) {
  var n = Math.floor(ctx.sampleRate * seconds), buffer = ctx.createBuffer(1, n, ctx.sampleRate), d = buffer.getChannelData(0), seed = 22222;
  for (var i = 0; i < n; i++) { seed = (seed * 16807) % 2147483647; d[i] = seed / 1073741823.5 - 1; }
  return buffer;
}

/* A room: noise dying away over `seconds`, darker as it goes */
function room(ctx, seconds) {
  var n = Math.floor(ctx.sampleRate * seconds), buffer = ctx.createBuffer(2, n, ctx.sampleRate), seed = 1234;
  for (var ch = 0; ch < 2; ch++) {
    var d = buffer.getChannelData(ch), low = 0;
    for (var i = 0; i < n; i++) {
      seed = (seed * 16807) % 2147483647;
      var x = i / n, soft = 0.55 * (1 - x) + 0.04;
      low += soft * ((seed / 1073741823.5 - 1) - low);
      d[i] = low * Math.pow(1 - x, 3) * Math.min(1, i / (ctx.sampleRate * 0.012));
    }
  }
  return buffer;
}

/* The desk: a fader for each voice into a compressor, with a shared room and an echo */
function desk(ctx, names, echoTime) {
  var out = ctx.createGain(), squash = ctx.createDynamicsCompressor(), wet = ctx.createConvolver(), wetGain = ctx.createGain();
  squash.threshold.value = -16; squash.ratio.value = 3; squash.attack.value = 0.01; squash.release.value = 0.25; squash.knee.value = 12;
  wet.buffer = room(ctx, 3.2); wetGain.gain.value = 0.9;
  var echo = ctx.createDelay(4), back = ctx.createGain(), tone = ctx.createBiquadFilter(), side = ctx.createStereoPanner();
  echo.delayTime.value = echoTime; back.gain.value = 0.42; tone.type = 'lowpass'; tone.frequency.value = 2200; side.pan.value = 0.35;
  echo.connect(tone); tone.connect(back); back.connect(echo); tone.connect(side); side.connect(out); tone.connect(wet);
  wet.connect(wetGain); wetGain.connect(out); out.connect(squash); squash.connect(ctx.destination);
  var bus = {};
  names.forEach(function (name) { bus[name] = ctx.createGain(); bus[name].connect(out); });
  return {
    out: out, end: squash, bus: bus,
    send: function (name, room, echoes) {
      if (room) { var g = ctx.createGain(); g.gain.value = room; bus[name].connect(g); g.connect(wet); }
      if (echoes) { var e = ctx.createGain(); e.gain.value = echoes; bus[name].connect(e); e.connect(echo); }
    }
  };
}

export function yearSynth(ctx, piece, seconds) {
  var d = desk(ctx, VOICES, seconds * 1.5), hiss = noise(ctx, 1), started = null, live = [];
  d.send('wind', 0.5, 0.4); d.send('solar', 0.8, 0.5); d.send('imports', 0.35, 0.25); d.send('gas', 0.45, 0); d.send('demand', 0.1, 0);
  // A slow drift in pitch, as on worn tape
  var drift = ctx.createOscillator(), depth = ctx.createGain();
  drift.frequency.value = 0.31; depth.gain.value = 7; drift.connect(depth); drift.start(0); live.push(drift);

  function voice(name, type, freq, at, peak, attack, decay, opts) {
    var o = ctx.createOscillator(), g = ctx.createGain(), last = g;
    opts = opts || {};
    o.type = type; o.frequency.value = freq; depth.connect(o.detune);
    g.gain.setValueAtTime(0, at); g.gain.linearRampToValueAtTime(peak, at + attack); g.gain.exponentialRampToValueAtTime(0.0001, at + attack + decay);
    if (opts.cut) {
      var f = ctx.createBiquadFilter(); f.type = 'lowpass'; f.Q.value = 2;
      f.frequency.setValueAtTime(opts.cut, at); f.frequency.exponentialRampToValueAtTime(Math.max(120, opts.cut * 0.25), at + decay);
      o.connect(f); f.connect(g);
    } else o.connect(g);
    if (opts.pan) { var p = ctx.createStereoPanner(); p.pan.value = opts.pan; g.connect(p); last = p; }
    last.connect(d.bus[name]);
    o.start(at); o.stop(at + attack + decay + 0.05);
    if (opts.fm) {
      var m = ctx.createOscillator(), mg = ctx.createGain();
      m.frequency.value = freq * opts.fm; mg.gain.setValueAtTime(freq * opts.index, at); mg.gain.exponentialRampToValueAtTime(1, at + decay * 0.6);
      m.connect(mg); mg.connect(o.frequency); m.start(at); m.stop(at + attack + decay + 0.05);
    }
  }
  function hit(at, vel, freq, q, decay, level) {
    var b = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain();
    b.buffer = hiss; f.type = 'bandpass'; f.frequency.value = freq; f.Q.value = q;
    g.gain.setValueAtTime(vel * level, at); g.gain.exponentialRampToValueAtTime(0.0001, at + decay);
    b.connect(f); f.connect(g); g.connect(d.bus.demand); b.start(at, (at * 7.31) % 0.8, decay + 0.02);
  }

  function note(n, at) {
    if (n.voice === 'wind') {
      voice('wind', 'triangle', hz(n.midi), at, 0.2 * n.vel, 0.006, 0.45 + seconds * 1.6, { cut: 900 + 3600 * n.vel, pan: (n.step % 7 - 3) / 5 });
      voice('wind', 'sine', hz(n.midi) * 2.003, at, 0.05 * n.vel, 0.004, 0.25);
    } else if (n.voice === 'solar') voice('solar', 'sine', hz(n.midi), at, 0.085 * n.vel, 0.003, 1.9, { fm: 3.5, index: 1.1, pan: n.step % 2 ? 0.5 : -0.5 });
    else if (n.voice === 'imports') voice('imports', 'square', hz(n.midi), at, 0.075 * n.vel, 0.008, 0.32, { cut: 1100, pan: -0.3 });
    else if (n.midi === 36) {
      var o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.setValueAtTime(135, at); o.frequency.exponentialRampToValueAtTime(44, at + 0.11);
      g.gain.setValueAtTime(0.62 * n.vel, at); g.gain.exponentialRampToValueAtTime(0.0001, at + 0.42);
      o.connect(g); g.connect(d.bus.demand); o.start(at); o.stop(at + 0.45);
    } else if (n.midi === 37) hit(at, n.vel, 1750, 1.4, 0.13, 0.75);
    else hit(at, n.vel, 8800, 0.9, 0.05, 0.5);
  }

  /* The held voices: oscillators for each month's chord, faded in and out, through faders that
     follow each day's level */
  function held(from, base) {
    var filter = ctx.createBiquadFilter(), gas = ctx.createGain(), nuclear = ctx.createGain(), coal = ctx.createGain(), grit = ctx.createWaveShaper();
    filter.type = 'lowpass'; filter.Q.value = 1.2;
    var curve = new Float32Array(257);
    for (var i = 0; i < 257; i++) curve[i] = Math.tanh((i - 128) / 128 * 5);
    grit.curve = curve;
    var dull = ctx.createBiquadFilter(); dull.type = 'lowpass'; dull.frequency.value = 420;
    filter.connect(gas); gas.connect(d.bus.gas); nuclear.connect(d.bus.nuclear); grit.connect(dull); dull.connect(coal); coal.connect(d.bus.coal);
    gas.gain.value = nuclear.gain.value = coal.gain.value = 0;
    piece.levels.forEach(function (l) {
      if (l.step < from - 1) return;
      var at = Math.max(ctx.currentTime, base + (l.step - from) * seconds);
      gas.gain.setTargetAtTime(0.02 + 0.13 * l.gas, at, seconds * 0.8);
      filter.frequency.setTargetAtTime(220 + 2400 * l.gas * l.gas, at, seconds * 0.8);
      nuclear.gain.setTargetAtTime(0.21 * l.nuclear, at, seconds);
      coal.gain.setTargetAtTime(0.16 * l.coal, at, seconds);
    });
    var end = base + (piece.played - from) * seconds;
    [gas, nuclear, coal].forEach(function (g) { g.gain.setTargetAtTime(0, Math.max(ctx.currentTime, end), 0.5); });
    piece.chords.forEach(function (c) {
      if (c.step + c.len <= from) return;
      var a = Math.max(base, base + (c.step - from) * seconds), b = base + (c.step + c.len - from) * seconds, fade = Math.min(0.9, (b - a) / 3);
      function tone(type, freq, detune, level, into) {
        var o = ctx.createOscillator(), g = ctx.createGain();
        o.type = type; o.frequency.value = freq; o.detune.value = detune; depth.connect(o.detune);
        g.gain.setValueAtTime(0, a); g.gain.linearRampToValueAtTime(level, a + fade); g.gain.setValueAtTime(level, b); g.gain.linearRampToValueAtTime(0, b + fade);
        o.connect(g); g.connect(into); o.start(a); o.stop(b + fade + 0.05); live.push(o);
      }
      c.midi.slice(1).forEach(function (m) { tone('sawtooth', hz(m), -8, 0.32, filter); tone('sawtooth', hz(m), 8, 0.32, filter); });
      tone('sine', hz(c.midi[0]), 0, 0.85, nuclear); tone('triangle', hz(c.midi[0]) * 2, 3, 0.16, nuclear);
      tone('sawtooth', hz(c.midi[0] - 12), -5, 0.4, grit); tone('sawtooth', hz(c.midi[0] - 5), 6, 0.22, grit);
    });
  }

  var next = 0, from = 0;
  return {
    /* Begin at a step. With all set every note is scheduled at once, for an offline render. */
    start: function (step, all) {
      from = step; started = ctx.currentTime + (all ? 0.05 : 0.12);
      next = piece.notes.findIndex(function (n) { return n.step >= step; });
      if (next < 0) next = piece.notes.length;
      held(step, started);
      this.feed(all ? Infinity : 0.3);
    },
    /* Schedule the notes due in the next `ahead` seconds: call often */
    feed: function (ahead) {
      while (next < piece.notes.length) {
        var at = started + (piece.notes[next].step - from) * seconds;
        if (at > ctx.currentTime + ahead) break;
        if (at >= ctx.currentTime - 0.02) note(piece.notes[next], Math.max(at, ctx.currentTime));   // late ones are skipped, not bunched up
        next++;
      }
    },
    position: function () { return started === null ? 0 : from + Math.max(0, ctx.currentTime - started) / seconds; },
    mute: function (name, off) { d.bus[name].gain.setTargetAtTime(off ? 0 : 1, ctx.currentTime, 0.04); },
    out: d.end,
    stop: function () {
      d.out.gain.setTargetAtTime(0, ctx.currentTime, 0.04);
      setTimeout(function () { live.forEach(function (o) { try { o.stop(); } catch (e) { /* already over */ } }); d.end.disconnect(); }, 400);
    }
  };
}

/* The grid now. Its hum is the mains' own: twice, four and six times the measured frequency, the
   notes a transformer sings. Beside each is the same note from a perfect 50 Hz, so when the grid is
   off they beat together: 0.05 Hz out is a slow swell every five seconds in the middle one. */
export var DRONE_VOICES = ['hum', 'wind', 'solar', 'gas', 'nuclear', 'imports'];
var JUST = [1, 9 / 8, 5 / 4, 3 / 2, 5 / 3];

export function droneSynth(ctx) {
  var d = desk(ctx, DRONE_VOICES, 0.9), live = [], now = {}, target = { f: 50 };
  d.send('hum', 0.2, 0); d.send('wind', 0.5, 0.3); d.send('solar', 0.9, 0.6); d.send('gas', 0.4, 0); d.send('imports', 0.5, 0.4);
  function osc(type, f, level, into) {
    var o = ctx.createOscillator(), g = ctx.createGain();
    o.type = type; o.frequency.value = f; g.gain.value = level; o.connect(g); g.connect(into); o.start(); live.push(o);
    return o;
  }
  var hums = [[2, 0.1], [4, 0.06], [6, 0.022]].map(function (p) {
    osc('sine', 50 * p[0], p[1], d.bus.hum);
    return [p[0], osc('sine', 50 * p[0], p[1], d.bus.hum)];
  });
  var gasTone = ctx.createBiquadFilter(), gasGain = ctx.createGain(), coreGain = ctx.createGain(), windTone = ctx.createBiquadFilter(), windGain = ctx.createGain();
  gasTone.type = 'lowpass'; gasTone.frequency.value = 300; gasGain.gain.value = coreGain.gain.value = windGain.gain.value = 0;
  gasTone.connect(gasGain); gasGain.connect(d.bus.gas); coreGain.connect(d.bus.nuclear);
  [[100, -7], [100, 7], [150, -6], [200, 5], [250, -4]].forEach(function (p) { osc('sawtooth', p[0], 0.2, gasTone).detune.value = p[1]; });
  osc('sine', 50, 0.8, coreGain); osc('triangle', 100, 0.12, coreGain);
  var air = ctx.createBufferSource(); air.buffer = noise(ctx, 5); air.loop = true; air.connect(windTone); air.start(); live.push(air);
  windTone.type = 'bandpass'; windTone.Q.value = 1.1; windTone.frequency.value = 500; windTone.connect(windGain); windGain.connect(d.bus.wind);
  var gust = ctx.createOscillator(), gustDepth = ctx.createGain(); gust.frequency.value = 0.07; gustDepth.gain.value = 180; gust.connect(gustDepth); gustDepth.connect(windTone.frequency); gust.start(); live.push(gust);

  function ring(name, f, level, length) {
    var o = ctx.createOscillator(), g = ctx.createGain(), p = ctx.createStereoPanner(), at = ctx.currentTime + 0.02;
    o.type = name === 'imports' ? 'triangle' : 'sine'; o.frequency.value = f; p.pan.value = Math.random() * 1.4 - 0.7;
    g.gain.setValueAtTime(0, at); g.gain.linearRampToValueAtTime(level, at + (name === 'wind' ? 0.25 : 0.01)); g.gain.exponentialRampToValueAtTime(0.0001, at + length);
    o.connect(g); g.connect(p); p.connect(d.bus[name]); o.start(at); o.stop(at + length + 0.05);
  }
  /* Notes fall at random, more often the more of each there is */
  var timer = setInterval(function () {
    function chance(perSecond) { return Math.random() < perSecond * 0.1; }
    function pick(octave) { return 50 * octave * JUST[Math.floor(Math.random() * 5)]; }
    if (chance((now.wind || 0) * 2.2)) ring('wind', pick(Math.random() < 0.5 ? 8 : 4), 0.05, 3.2);
    if (chance((now.solar || 0) * 5)) ring('solar', pick(16) * (Math.random() < 0.4 ? 2 : 1), 0.035, 2.6);
    if (chance((now.imports || 0) * 1.6)) ring('imports', pick(2), 0.09, 1.8);
  }, 100);
  live.push({ stop: function () { clearInterval(timer); } });

  return {
    /* shares: 0 to 1 by source; f: Hz */
    set: function (shares, f) {
      var t = ctx.currentTime;
      now = shares;
      if (f && f > 48 && f < 52) { target.f = f; hums.forEach(function (x) { x[1].frequency.setTargetAtTime(f * x[0], t, 1.5); }); }
      gasGain.gain.setTargetAtTime(0.22 * Math.min(1, (shares.gas || 0) / 0.55), t, 2); gasTone.frequency.setTargetAtTime(180 + 1500 * (shares.gas || 0), t, 2);
      coreGain.gain.setTargetAtTime(0.3 * Math.min(1, (shares.nuclear || 0) / 0.25), t, 2);
      windGain.gain.setTargetAtTime(0.22 * Math.min(1, (shares.wind || 0) / 0.6), t, 2); windTone.frequency.setTargetAtTime(280 + 900 * (shares.wind || 0), t, 2);
    },
    mute: function (name, off) { d.bus[name].gain.setTargetAtTime(off ? 0 : 1, ctx.currentTime, 0.1); },
    out: d.end,
    stop: function () {
      d.out.gain.setTargetAtTime(0, ctx.currentTime, 0.12);
      setTimeout(function () { live.forEach(function (o) { try { o.stop(); } catch (e) { /* already over */ } }); d.end.disconnect(); }, 900);
    }
  };
}
