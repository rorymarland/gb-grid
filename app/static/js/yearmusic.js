/* The year's electricity as music: pure functions from the daily mix to notes, and notes to a MIDI file.
   No sound here (that's gridsynth.js), so test/test_music.mjs can check it by hand.

   A day is one step and a week is seven, so the music is in 7/8 with Monday on the first beat.
   Every rule is a plain reading of the figures, on scales that are the same for every year:

     wind      the melody: a note a day, higher the more of the day's electricity was wind
     solar     a bell on each day sunnier than the one before, higher the sunnier
     imports   an answering note, two octaves down, every other day
     gas       a chord held through the month, louder and brighter the more gas ran
     nuclear   the bass, steady
     coal      a growl beneath it
     demand    the drums: working days only, harder on days that used more

   Everything is drawn from one key (F major and its relative, D minor), so any mix of it is in tune. */

export var MELODY = [5, 7, 9, 12, 14];              // F major pentatonic, as semitones above C
export var VOICES = ['wind', 'solar', 'imports', 'gas', 'nuclear', 'coal', 'demand'];
/* A chord for each month: minor in the dark months, major in the light ones. Bass note first. */
export var CHORDS = [
  [38, 57, 60, 65], [34, 57, 62, 65], [41, 57, 60, 67], [36, 55, 62, 64], [43, 58, 62, 65], [41, 57, 60, 64],
  [36, 55, 60, 64], [41, 57, 60, 65], [34, 58, 62, 65], [43, 58, 62, 67], [45, 57, 60, 64], [38, 57, 62, 65]
];

export function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

/* The nth note of the pentatonic scale from the octave starting at `base` (a MIDI C) */
export function degree(n, base) { return base + 12 * Math.floor(n / 5) + MELODY[((n % 5) + 5) % 5]; }

/* daily: /api/review/days. Returns { year, steps, offset, notes, levels, chords }:
     offset  how many days after a Monday the year starts, so step 0 falls partway through a bar
     notes   [{ step, voice, midi, vel (0 to 1), len (steps) }]
     levels  [{ step, gas, nuclear, coal }], 0 to 1, for the voices that are held
     chords  [{ step, len, midi: [..] }], one a month */
export function compose(daily, year) {
  var start = Date.UTC(year, 0, 1), steps = Math.round((Date.UTC(year + 1, 0, 1) - start) / 86400000);
  var offset = (new Date(start).getUTCDay() + 6) % 7;
  var at = {}; daily.fuels.forEach(function (k, j) { at[k] = j; });
  var days = [], sum = 0;
  daily.days.forEach(function (d) {
    var step = Math.round((d[0] * 1000 + 43200000 - start) / 86400000 - 0.5);
    var total = d[1].reduce(function (a, b) { return a + b; }, 0);
    if (total <= 0 || step < 0 || step >= steps) return;
    var share = {};
    daily.fuels.forEach(function (k) { share[k] = d[1][at[k]] / total; });
    days.push({ step: step, share: share, total: total }); sum += total;
  });
  var mean = days.length ? sum / days.length : 1;
  var notes = [], levels = [], before = null;
  function monthOf(step) { return new Date(start + step * 86400000).getUTCMonth(); }
  days.forEach(function (d) {
    var weekday = (d.step + offset) % 7, s = d.share, chord = CHORDS[monthOf(d.step)];
    if (s.wind > 0.01) {
      var w = clamp(s.wind / 0.65, 0, 1);
      notes.push({ step: d.step, voice: 'wind', midi: degree(Math.round(w * 13), 48), vel: 0.3 + 0.65 * w, len: 1 });
    }
    if (s.solar > 0.03 && before && s.solar > before.solar) {
      var sun = clamp(s.solar / 0.25, 0, 1);
      notes.push({ step: d.step, voice: 'solar', midi: degree(Math.round(sun * 7), 72), vel: 0.2 + 0.6 * sun, len: 2 });
    }
    if (s.imports > 0.03 && d.step % 2 === 1) {
      var i = clamp(s.imports / 0.3, 0, 1);
      notes.push({ step: d.step, voice: 'imports', midi: chord[1 + ((d.step - 1) / 2) % 3] - 12, vel: 0.25 + 0.6 * i, len: 1 });
    }
    if (weekday < 5) {
      // How far above or below the year's average day: a tenth either way is a lot
      var hard = clamp(0.5 + (d.total / mean - 1) * 1.6, 0.12, 1);
      if (weekday === 0 || (weekday === 3 && hard > 0.5)) notes.push({ step: d.step, voice: 'demand', midi: 36, vel: hard, len: 1 });
      if (weekday === 2) notes.push({ step: d.step, voice: 'demand', midi: 37, vel: hard * 0.8, len: 1 });
      notes.push({ step: d.step, voice: 'demand', midi: 42, vel: hard * (weekday % 2 ? 0.45 : 0.7), len: 1 });
    }
    levels.push({ step: d.step, gas: clamp(s.gas / 0.55, 0, 1), nuclear: clamp(s.nuclear / 0.3, 0, 1), coal: clamp((s.coal || 0) / 0.45, 0, 1) });
    before = s;
  });
  var last = days.length ? days[days.length - 1].step + 1 : 0, chords = [];
  for (var m = 0; m < 12; m++) {
    var a = Math.round((Date.UTC(year, m, 1) - start) / 86400000), b = Math.min(last, Math.round((Date.UTC(year, m + 1, 1) - start) / 86400000));
    if (b > a) chords.push({ step: a, len: b - a, midi: CHORDS[m] });
  }
  return { year: year, steps: steps, played: last, offset: offset, notes: notes, levels: levels, chords: chords };
}

/* ---- a standard MIDI file: a track for each voice, in 7/8 with bars starting on Mondays ---- */

var TICKS = 480;                                    // to a quarter note; a day is an eighth

function varlen(n) {
  var out = [n & 127];
  while ((n >>= 7)) out.unshift((n & 127) | 128);
  return out;
}
function ascii(text) { return Array.from(text).map(function (ch) { return ch.charCodeAt(0) & 127; }); }
function u32(n) { return [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255]; }

function track(name, events) {
  var bytes = [0, 0xff, 3].concat(varlen(name.length), ascii(name)), now = 0;
  // Notes ending go before notes starting at the same moment, so repeated notes sound again
  events.map(function (e, i) { return [e[0], e[1], i, e[2]]; })
    .sort(function (a, b) { return a[0] - b[0] || a[1] - b[1] || a[2] - b[2]; })
    .forEach(function (e) { bytes = bytes.concat(varlen(e[0] - now), e[3]); now = e[0]; });
  bytes = bytes.concat([0, 0xff, 0x2f, 0]);
  return ascii('MTrk').concat(u32(bytes.length), bytes);
}

/* piece: from compose(); seconds: how long a day lasts. voices: which to include (all by default). */
export function midiFile(piece, seconds, voices) {
  var step = TICKS / 2, lead = piece.offset * step, tempo = Math.round(seconds * 2 * 1e6);
  function tick(s) { return lead + Math.round(s * step); }
  function v7(v) { return Math.round(clamp(v, 0, 1) * 126) + 1; }
  var tracks = [track('Britain’s electricity in '.replace('’', "'") + piece.year, [
    [0, 0, [0xff, 0x51, 3, (tempo >> 16) & 255, (tempo >> 8) & 255, tempo & 255]], [0, 0, [0xff, 0x58, 4, 7, 3, 24, 8]]])];
  VOICES.filter(function (v) { return !voices || voices.indexOf(v) >= 0; }).forEach(function (voice, n) {
    var channel = voice === 'demand' ? 9 : n < 9 ? n : n + 1, events = [];
    function note(at, len, midi, vel) {
      events.push([tick(at), 1, [0x90 | channel, midi, v7(vel)]], [tick(at + len) - 1, 0, [0x80 | channel, midi, 0]]);
    }
    if (voice === 'gas' || voice === 'nuclear' || voice === 'coal') {
      if (!piece.levels.some(function (l) { return l[voice] > 0.005; })) return;
      piece.chords.forEach(function (c) {
        (voice === 'gas' ? c.midi.slice(1) : [voice === 'coal' ? c.midi[0] - 12 : c.midi[0]]).forEach(function (m) { note(c.step, c.len, m, 0.7); });
      });
      // The day's level as expression, to map to a filter or volume
      piece.levels.forEach(function (l) { events.push([tick(l.step), 0, [0xb0 | channel, 11, Math.round(l[voice] * 127)]]); });
    } else {
      piece.notes.forEach(function (x) { if (x.voice === voice) note(x.step, x.len, x.midi, x.vel); });
    }
    if (events.length) tracks.push(track(voice.charAt(0).toUpperCase() + voice.slice(1), events));
  });
  return new Uint8Array(ascii('MThd').concat(u32(6), [0, 1, 0, tracks.length, TICKS >> 8, TICKS & 255], tracks.reduce(function (a, b) { return a.concat(b); }, [])));
}

/* Rendered audio as a 16-bit stereo WAV, scaled to a peak of -1 dB */
export function wavFile(left, right, rate) {
  var n = left.length, view = new DataView(new ArrayBuffer(44 + n * 4)), peak = 0, i;
  for (i = 0; i < n; i++) peak = Math.max(peak, Math.abs(left[i]), Math.abs(right[i]));
  var gain = peak > 0 ? 0.891 / peak : 0;
  function put(at, text) { ascii(text).forEach(function (b, j) { view.setUint8(at + j, b); }); }
  put(0, 'RIFF'); view.setUint32(4, 36 + n * 4, true); put(8, 'WAVEfmt '); view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); view.setUint16(22, 2, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 4, true);
  view.setUint16(32, 4, true); view.setUint16(34, 16, true); put(36, 'data'); view.setUint32(40, n * 4, true);
  for (i = 0; i < n; i++) {
    view.setInt16(44 + i * 4, Math.round(left[i] * gain * 32767), true);
    view.setInt16(46 + i * 4, Math.round(right[i] * gain * 32767), true);
  }
  return view.buffer;
}
