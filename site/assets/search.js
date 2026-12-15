// Searches the briefings in the browser. Loads one month of stories at a time, newest first.
(function () {
  'use strict';
  var input = document.getElementById('q');
  var status = document.getElementById('status');
  var results = document.getElementById('results');
  var manifest = null;
  var cache = {};

  function words(q) {
    return q.toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '').split(/[^a-z0-9]+/).filter(function (w) { return w.length > 1; });
  }

  function fetchJson(path) {
    return fetch(path, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    });
  }

  function load(month) {
    if (!cache[month]) cache[month] = fetchJson('/search/' + month + '.json');
    return cache[month];
  }

  function score(rec, terms) {
    var title = rec.t.toLowerCase();
    var bag = ' ' + rec.w + ' ';
    var total = 0;
    for (var i = 0; i < terms.length; i++) {
      var t = terms[i];
      var hit = 0;
      if (title.indexOf(t) >= 0) hit += 5;
      if (bag.indexOf(' ' + t + ' ') >= 0) hit += 3;
      else if (bag.indexOf(' ' + t) >= 0) hit += 1;
      if (!hit) return 0;
      total += hit;
    }
    return total;
  }

  function item(rec) {
    var li = document.createElement('li');
    var a = document.createElement('a');
    a.href = rec.u;
    a.textContent = rec.t;
    var meta = document.createElement('small');
    meta.textContent = ' ' + rec.a + ', ' + new Date(rec.d + 'T00:00:00Z').toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' });
    var p = document.createElement('p');
    p.textContent = rec.s || '';
    li.appendChild(a);
    li.appendChild(meta);
    li.appendChild(p);
    return li;
  }

  var run = 0;
  function search(q) {
    var mine = ++run;
    var terms = words(q);
    results.textContent = '';
    if (!terms.length) { status.textContent = ''; return; }
    status.textContent = 'Searching…';
    var found = 0;
    var months = manifest.months.slice();
    function next() {
      if (mine !== run) return;
      if (!months.length || found >= 40) {
        status.textContent = found ? found + (found === 1 ? ' story' : ' stories') + (months.length ? ' (newest first; there may be more in older months)' : '') : 'Nothing matched. Try fewer or other words.';
        return;
      }
      var month = months.shift();
      load(month).then(function (recs) {
        if (mine !== run) return;
        var hits = recs.map(function (r) { return [score(r, terms), r]; }).filter(function (x) { return x[0] > 0; });
        hits.sort(function (x, y) { return y[0] - x[0] || (x[1].d < y[1].d ? 1 : -1); });
        hits.forEach(function (x) { if (found < 40) { results.appendChild(item(x[1])); found++; } });
        next();
      }).catch(function () { status.textContent = 'Search couldn’t load. Try again in a moment.'; });
    }
    next();
  }

  var timer;
  input.addEventListener('input', function () {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var q = input.value.trim();
      history.replaceState(null, '', q ? '?q=' + encodeURIComponent(q) : location.pathname);
      if (manifest) search(q);
    }, 200);
  });
  input.form.addEventListener('submit', function (ev) { ev.preventDefault(); if (manifest) search(input.value.trim()); });

  fetchJson('/search/index.json').then(function (m) {
    manifest = m;
    var q = new URLSearchParams(location.search).get('q');
    if (q) { input.value = q; search(q); }
  }).catch(function () { status.textContent = 'Search couldn’t load. Try again in a moment.'; });

})();
