// Tests for the year as music (run: node test/test_music.mjs)
import { compose, midiFile, wavFile, degree, CHORDS } from '../app/static/js/yearmusic.js';

let failures = 0;
function check(name, ok, detail) { if (!ok) { failures++; console.log('FAIL', name, detail === undefined ? '' : JSON.stringify(detail)); } }

const fuels = ['gas', 'coal', 'nuclear', 'wind', 'solar', 'biomass', 'hydro', 'imports', 'storage', 'other'];
const F_MAJOR = new Set([5, 7, 9, 10, 0, 2, 4]);
// 2026 starts on a Thursday. UK midnights: an hour earlier than UTC's from 29 March to 24 October
function midnight(i) { const t = Date.UTC(2026, 0, 1 + i) / 1000; return i > 87 && i <= 297 ? t - 3600 : t; }
function day(i, v) { return [midnight(i), fuels.map(f => v[f] || 0)]; }
const days = [];
for (let i = 0; i < 355; i++) days.push(day(i, { wind: 390, gas: 275, nuclear: 150, imports: 100, solar: 50 + (i === 10 ? 20 : 0), other: 35 }));
days[20] = day(20, { wind: 0, gas: 800 });
const piece = compose({ fuels, days }, 2026);
check('steps and offset', piece.steps === 365 && piece.offset === 3 && piece.played === 355, [piece.steps, piece.offset, piece.played]);
check('a level for each day, once, through both clock changes', piece.levels.length === 355 && piece.levels.every((l, i) => l.step === i));
const wind = piece.notes.filter(n => n.voice === 'wind');
check('a wind note a day, except the day without any', wind.length === 354 && !wind.some(n => n.step === 20));
// 390 of 1,000 GWh is 39%, which is 0.6 of the scale's 65%: degree 8, the 4th note (9 = A... index 3) an octave up
check('wind pitch by hand', wind[0].midi === degree(8, 48) && degree(8, 48) === 48 + 12 + 12 && Math.abs(wind[0].vel - (0.3 + 0.65 * 0.6)) < 1e-9, wind[0]);
check('bells only on sunnier days', piece.notes.filter(n => n.voice === 'solar').map(n => n.step).join() === '10,21', piece.notes.filter(n => n.voice === 'solar').map(n => n.step));
const drums = piece.notes.filter(n => n.voice === 'demand');
check('no drums at weekends', drums.every(n => (n.step + 3) % 7 < 5) && !drums.some(n => [2, 3, 9, 10].includes(n.step)) && drums.some(n => n.step === 4 && n.midi === 36));
check('gas level', Math.abs(piece.levels[0].gas - 0.5) < 1e-9 && piece.levels[20].gas === 1 && piece.levels[0].coal === 0);
check('chords cover the days played', piece.chords.length === 12 && piece.chords.reduce((a, x) => a + x.len, 0) === 355 && piece.chords[1].step === 31);
check('every note in F major', piece.notes.filter(n => n.voice !== 'demand').every(n => F_MAJOR.has(n.midi % 12)) && CHORDS.flat().every(m => F_MAJOR.has(m % 12)));
check('notes in order, for the scheduler', piece.notes.every((n, i) => !i || n.step >= piece.notes[i - 1].step));
check('nothing to play', compose({ fuels, days: [] }, 2027).notes.length === 0 && compose({ fuels, days: [] }, 2027).played === 0);

// The MIDI file, read back by a separate reader
function read(bytes) {
  let p = 0; const text = n => String.fromCharCode(...bytes.slice(p, p += n)), num = n => { let v = 0; while (n--) v = v * 256 + bytes[p++]; return v; };
  const varlen = () => { let v = 0, b; do { b = bytes[p++]; v = v * 128 + (b & 127); } while (b & 128); return v; };
  if (text(4) !== 'MThd' || num(4) !== 6) throw new Error('header');
  const out = { format: num(2), tracks: [], count: num(2), division: num(2) };
  while (p < bytes.length) {
    if (text(4) !== 'MTrk') throw new Error('track');
    const end = num(4) + p, t = { notes: [], cc: 0, open: 0 }; let now = 0; const held = {};
    while (p < end) {
      now += varlen(); const s = bytes[p++];
      if (s === 0xff) { const type = bytes[p++], n = varlen(), d = bytes.slice(p, p += n); if (type === 3) t.name = String.fromCharCode(...d); if (type === 0x51) t.tempo = d[0] * 65536 + d[1] * 256 + d[2]; if (type === 0x58) t.sig = [d[0], 2 ** d[1]]; if (type === 0x2f) t.end = now; continue; }
      const a = bytes[p++], b = bytes[p++]; if (a > 127 || b > 127) throw new Error('data byte');
      if (s >> 4 === 9) { if (held[a] !== undefined) t.open++; held[a] = now; t.notes.push({ at: now, midi: a, vel: b, ch: s & 15 }); }
      else if (s >> 4 === 8) { if (held[a] === undefined) t.open++; delete held[a]; } else if (s >> 4 === 11) t.cc++; else throw new Error('status ' + s);
    }
    t.open += Object.keys(held).length; if (p !== end) throw new Error('length'); out.tracks.push(t);
  }
  return out;
}
const midi = read(midiFile(piece, 1 / 3));
check('midi: format, division and tracks', midi.format === 1 && midi.division === 480 && midi.count === midi.tracks.length && midi.tracks.map(t => t.name).slice(1).join() === 'Wind,Solar,Imports,Gas,Nuclear,Demand', midi.tracks.map(t => t.name));
check('midi: 7/8 at 90 to the minute', midi.tracks[0].sig.join() === '7,8' && midi.tracks[0].tempo === 666667, midi.tracks[0]);
check('midi: every note ends', midi.tracks.every(t => t.open === 0));
check('midi: the first Monday is on a bar line', midi.tracks.find(t => t.name === 'Demand').notes.filter(n => n.midi === 36).every(n => n.at % (7 * 240) === 0 || n.at % (7 * 240) === 720)
  && midi.tracks.find(t => t.name === 'Demand').notes.some(n => n.midi === 36 && n.at === 7 * 240));   // Monday 5 January
check('midi: drums on channel 10, levels as controllers', midi.tracks.find(t => t.name === 'Demand').notes[0].ch === 9 && midi.tracks.find(t => t.name === 'Gas').cc === 355);
check('midi: voices left out', read(midiFile(piece, 0.5, ['wind'])).tracks.length === 2);

const wav = new DataView(wavFile(new Float32Array([0, 2, -1]), new Float32Array([0, 0.5, 0]), 44100));
check('wav: size and peak at -1 dB', wav.byteLength === 56 && wav.getUint32(4, true) === 48 && wav.getUint32(40, true) === 12 && wav.getInt16(48, true) === Math.round(0.891 * 32767), wav.getInt16(48, true));
check('wav: silence stays silent', new DataView(wavFile(new Float32Array(2), new Float32Array(2), 44100)).getInt16(44, true) === 0);

console.log('music tests:', failures ? failures + ' failed' : 'all passed');
process.exit(failures ? 1 : 0);
