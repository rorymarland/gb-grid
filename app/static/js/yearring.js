/* The year as a ring with a spoke for each day, shared by the picture (Year in review) and Listen. */
import G from '/static/js/gb.js';
import { FUEL_ORDER, fuelColour } from '/static/js/charts.js';

var parts = new Intl.DateTimeFormat('en-GB', { year: 'numeric', month: 'numeric', day: 'numeric', timeZone: G.TZ });

export function daysIn(year) { return Math.round((Date.UTC(year + 1, 0, 1) - Date.UTC(year, 0, 1)) / 86400000); }

/* Which day of the year a UK midnight starts, counting from 0 */
export function dayIndex(t, year) {
  var p = {};
  parts.formatToParts(new Date((t + 43200) * 1000)).forEach(function (x) { p[x.type] = +x.value; });
  return Math.round((Date.UTC(p.year, p.month - 1, p.day) - Date.UTC(year, 0, 1)) / 86400000);
}

/* /api/review/days as spokes: { year, length, order, rows: [{ i, v: GWh by order, total }], most } */
export function spokes(daily, year) {
  var order = FUEL_ORDER.filter(function (k) { return daily.fuels.indexOf(k) >= 0; });
  var columns = order.map(function (k) { return daily.fuels.indexOf(k); });
  var rows = daily.days.map(function (d) {
    var v = columns.map(function (j) { return d[1][j]; });
    return { i: dayIndex(d[0], year), t: d[0], v: v, total: v.reduce(function (a, b) { return a + b; }, 0) };
  });
  return { year: year, length: daysIn(year), order: order, rows: rows, most: Math.max.apply(null, rows.map(function (r) { return r.total; }).concat([1])) };
}

/* Each source is one shape reaching out to its running total, drawn from the outermost in, so
   neighbouring days and sources meet without seams. The caller paints over the middle. */
export function drawSpokes(c, ring, x, y, inner, outer, rows) {
  var step = Math.PI * 2 / ring.length;
  for (var top = ring.order.length - 1; top >= 0; top--) {
    c.beginPath();
    (rows || ring.rows).forEach(function (r) {
      var sum = 0;
      for (var j = 0; j <= top; j++) sum += r.v[j];
      var a = -Math.PI / 2 + r.i * step;
      c.moveTo(x, y); c.arc(x, y, inner + (outer - inner) * sum / ring.most, a, a + step); c.closePath();
    });
    c.fillStyle = fuelColour(ring.order[top]); c.fill();
  }
}
