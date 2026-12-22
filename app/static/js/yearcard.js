/* The year in a picture: a ring with a spoke for each day, drawn on a canvas to save or share.
   Built from the mix rather than carbon intensity, which NESO sometimes corrects long afterwards.
   Your home's figures are only drawn when asked for, as the picture is made to be sent to people. */
import G from '/static/js/gb.js';
import { FUEL_ORDER, FUEL_NAMES, fuelColour } from '/static/js/charts.js';

var byId = G.byId, num = G.num;
var W = 1080, H = 1350, SCALE = 2;
var CX = W / 2, CY = 618, INNER = 196, OUTER = 432, LABELS = 462;
var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
var TEXT = '"Hanken Grotesk", system-ui, sans-serif', DISPLAY = '"Instrument Sans", "Hanken Grotesk", system-ui, sans-serif';
var dayMonth = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', timeZone: G.TZ });

function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function pct(v) { return Math.round(v * 100) + '%'; }
function noon(t) { return new Date((t + 43200) * 1000); }

/* Which day of the year a UK midnight starts, counting from 0 */
function dayIndex(t, year) {
  var p = {};
  new Intl.DateTimeFormat('en-GB', { year: 'numeric', month: 'numeric', day: 'numeric', timeZone: G.TZ }).formatToParts(noon(t)).forEach(function (x) { p[x.type] = +x.value; });
  return Math.round((Date.UTC(p.year, p.month - 1, p.day) - Date.UTC(year, 0, 1)) / 86400000);
}

export function drawYearCard(canvas, review, daily, withHome) {
  var g = review.grid, year = review.year, f = g.figures;
  var c = canvas.getContext('2d');
  canvas.width = W * SCALE; canvas.height = H * SCALE;
  c.setTransform(SCALE, 0, 0, SCALE, 0, 0);
  var ink = css('--ink'), ink2 = css('--ink-2'), muted = css('--muted'), hair = css('--hair'), page = css('--page');
  function text(str, x, y, font, fill, align) { c.font = font; c.fillStyle = fill; c.textAlign = align || 'left'; c.fillText(str, x, y); }
  c.textBaseline = 'alphabetic';
  c.fillStyle = page; c.fillRect(0, 0, W, H);

  text('Britain’s electricity, day by day', 60, 88, '650 46px ' + DISPLAY, ink);
  text('Each spoke is a day: its length is the electricity used, its colours where it came from.', 60, 128, '400 23px ' + TEXT, ink2);

  /* The ring. Each source is one shape reaching out to its running total, drawn from the outermost in,
     so neighbouring days and sources meet without seams. */
  var length = Math.round((Date.UTC(year + 1, 0, 1) - Date.UTC(year, 0, 1)) / 86400000), step = Math.PI * 2 / length;
  var order = FUEL_ORDER.filter(function (k) { return daily.fuels.indexOf(k) >= 0; });
  var columns = order.map(function (k) { return daily.fuels.indexOf(k); });
  var rows = daily.days.map(function (d) { return { i: dayIndex(d[0], year), v: columns.map(function (j) { return d[1][j]; }) }; });
  var most = Math.max.apply(null, rows.map(function (r) { return r.v.reduce(function (a, b) { return a + b; }, 0); }).concat([1]));
  c.strokeStyle = hair; c.lineWidth = 2;
  c.beginPath(); c.arc(CX, CY, INNER + 1, 0, Math.PI * 2); c.stroke();
  for (var top = order.length - 1; top >= 0; top--) {
    c.beginPath();
    rows.forEach(function (r) {
      var sum = 0;
      for (var j = 0; j <= top; j++) sum += r.v[j];
      var a = -Math.PI / 2 + r.i * step, radius = INNER + (OUTER - INNER) * sum / most;
      c.moveTo(CX, CY); c.arc(CX, CY, radius, a, a + step); c.closePath();
    });
    c.fillStyle = fuelColour(order[top]); c.fill();
  }
  c.beginPath(); c.arc(CX, CY, INNER, 0, Math.PI * 2); c.fillStyle = page; c.fill();
  MONTHS.forEach(function (name, m) {
    var first = (Date.UTC(year, m, 1) - Date.UTC(year, 0, 1)) / 86400000, next = (Date.UTC(year, m + 1, 1) - Date.UTC(year, 0, 1)) / 86400000;
    var edge = -Math.PI / 2 + first * step, mid = -Math.PI / 2 + (first + next) / 2 * step;
    c.beginPath(); c.moveTo(CX + Math.cos(edge) * (INNER - 9), CY + Math.sin(edge) * (INNER - 9));
    c.lineTo(CX + Math.cos(edge) * (INNER - 2), CY + Math.sin(edge) * (INNER - 2)); c.strokeStyle = muted; c.lineWidth = 1.5; c.stroke();
    text(name, CX + Math.cos(mid) * LABELS, CY + Math.sin(mid) * LABELS + 7, '500 21px ' + TEXT, muted, 'center');
  });

  text(String(year), CX, CY - 34, '700 104px ' + DISPLAY, ink, 'center');
  text(g.whole ? 'the whole year' : 'to ' + dayMonth.format(new Date((g.to - 43200) * 1000)), CX, CY + 2, '400 23px ' + TEXT, ink2, 'center');
  text(pct(f.zero), CX, CY + 84, '650 58px ' + TEXT, ink, 'center');
  text('zero-carbon', CX, CY + 114, '400 23px ' + TEXT, ink2, 'center');

  /* The sources: two rows of five */
  var shown = order.filter(function (k) { return f.mix[k] >= 0.005; }).sort(function (a, b) { return f.mix[b] - f.mix[a]; }).slice(0, 10);
  var per = shown.length > 5 ? Math.ceil(shown.length / 2) : 5, col = (W - 120) / per;
  shown.forEach(function (k, i) {
    var x = 60 + (i % per) * col, y = 1142 + Math.floor(i / per) * 40;
    c.fillStyle = fuelColour(k); c.beginPath(); c.roundRect(x, y - 16, 18, 18, 4); c.fill();
    text(FUEL_NAMES[k], x + 27, y, '400 22px ' + TEXT, ink2);
    var w = c.measureText(FUEL_NAMES[k] + ' ').width;
    text(pct(f.mix[k]), x + 27 + w, y, '650 22px ' + TEXT, ink);
  });

  /* One line of facts: the grid's, or your home's */
  var facts = [], home = withHome && review.home;
  if (home) {
    var t = home.total;
    facts.push([G.int(t.e) + ' kWh', 'of electricity at home']);
    if (num(t.g)) facts.push([G.int(t.g) + ' kWh', 'of gas']);
    if (num(home.kg)) facts.push([home.kg >= 1000 ? (home.kg / 1000).toFixed(1) + ' t' : G.int(home.kg) + ' kg', 'of CO₂ from both']);
  } else {
    var windy = g.bests.filter(function (b) { return b.key === 'windiest-day'; })[0];
    if (windy) facts.push([dayMonth.format(noon(windy.t)), 'the windiest day']);
    facts.push([Math.round(f.twh) + ' TWh', 'of electricity used']);
    if (g.before) {
      var change = Math.round((f.zero - g.before.zero) * 1000) / 10;
      facts.push([(change > 0 ? '+' : change < 0 ? '−' : '') + Math.abs(change).toFixed(1) + (Math.abs(change) === 1 ? ' point' : ' points'),
        g.whole ? 'zero-carbon, on ' + (year - 1) : 'zero-carbon, year on year']);
    }
  }
  c.fillStyle = hair; c.fillRect(60, 1210, W - 120, 1.5);
  facts.forEach(function (fact, i) {
    var x = 60 + i * (W - 120) / 3;
    text(fact[0], x, 1254, '650 32px ' + TEXT, ink);
    text(fact[1], x, 1283, '400 21px ' + TEXT, ink2);
  });
  text('Supported by National Energy SO Open Data. Made with GB Grid.', 60, 1325, '400 17px ' + TEXT, muted);

  canvas.setAttribute('aria-label', 'Britain’s electricity in ' + year + (g.whole ? '' : ' so far') + ' as a ring with a spoke for each day. ' + pct(f.zero) + ' was zero-carbon. ' +
    shown.map(function (k) { return FUEL_NAMES[k] + ' ' + pct(f.mix[k]); }).join(', ') + '. ' + facts.map(function (x) { return x[0] + ' ' + x[1]; }).join(', ') + '.');
}

export function setupYearCard(current) {
  var dialog = byId('card'), canvas = byId('card-canvas'), note = byId('card-note'), box = byId('card-home');
  var drawn = null, file = null, turn = 0;

  function name() { return 'gb-grid-' + drawn.review.year + '.png'; }
  function draw() {
    drawYearCard(canvas, drawn.review, drawn.daily, box.checked);
    // Made ready now: browsers only allow sharing straight after a tap, not after waiting for a file
    var mine = ++turn;
    file = null;
    byId('card-save').disabled = true;
    canvas.toBlob(function (blob) {
      if (mine !== turn || !blob) return;
      file = new File([blob], name(), { type: 'image/png' });
      byId('card-save').disabled = false;
      byId('card-share').hidden = !(navigator.canShare && navigator.canShare({ files: [file] }));
    }, 'image/png');
  }

  byId('picture').addEventListener('click', function () {
    var review = current();
    if (!review || !review.grid) return;
    note.textContent = '';
    box.checked = false;
    byId('card-home-row').hidden = !review.home;
    Promise.all([
      fetch('/api/review/days?year=' + review.year).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }),
      document.fonts.load('650 40px "Hanken Grotesk"'), document.fonts.load('700 40px "Instrument Sans"')
    ]).then(function (got) {
      drawn = { review: review, daily: got[0] };
      dialog.showModal();
      draw();
    }).catch(function () { byId('status').textContent = 'The picture couldn’t be made: the dashboard server didn’t answer. Try again in a moment.'; });
  });
  box.addEventListener('change', draw);
  byId('card-close').addEventListener('click', function () { dialog.close(); });
  dialog.addEventListener('click', function (e) { if (e.target === dialog) dialog.close(); });
  byId('card-save').addEventListener('click', function () {
    if (!file) return;
    var url = URL.createObjectURL(file), a = G.h('a', { href: url, download: file.name });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
    note.textContent = 'Saved as ' + file.name + '.';
  });
  byId('card-share').addEventListener('click', function () {
    if (file) navigator.share({ files: [file], title: 'Britain’s electricity in ' + drawn.review.year }).catch(function () { /* closed without sharing */ });
  });
}
