// Prototype behaviour: wire map drawing, trace highlight and filters. No inline handlers (CSP-safe).
(function () {
  if (matchMedia('(min-width: 861px)').matches) {
    document.querySelectorAll('details[data-open-wide]').forEach(function (d) { d.open = true; });
  }
})();
(function () {
  var map = document.getElementById('wiremap');
  if (!map) return;
  var svg = map.querySelector('.wires');
  function draw() {
    if (getComputedStyle(svg).display === 'none') return;
    var mb = map.getBoundingClientRect(), out = '';
    svg.setAttribute('viewBox', '0 0 ' + mb.width + ' ' + mb.height);
    map.querySelectorAll('.reqcard').forEach(function (q) {
      if (q.hidden) return;
      var a = q.getBoundingClientRect(), cls = q.classList.contains('v-strong') ? 'strong' : 'partial';
      (q.dataset.ev || '').split(',').filter(Boolean).forEach(function (id) {
        var l = map.querySelector('.rline[data-id="' + id + '"]'); if (!l) return;
        var b = l.getBoundingClientRect();
        var x1 = a.right - mb.left + 4, y1 = a.top + a.height / 2 - mb.top;
        var x2 = b.left - mb.left - 1, y2 = b.top + 23 - mb.top, dx = (x2 - x1) * 0.55;
        out += '<path class="' + cls + '" data-r="' + q.dataset.id + '" data-l="' + id + '" d="M' + x1 + ',' + y1 +
          ' C' + (x1 + dx) + ',' + y1 + ' ' + (x2 - dx) + ',' + y2 + ' ' + x2 + ',' + y2 + '"/>';
      });
    });
    svg.innerHTML = out;
  }
  function focus(rid, lids) {
    map.classList.toggle('focus', !!rid);
    map.querySelectorAll('.reqcard').forEach(function (q) { q.classList.toggle('on', q.dataset.id === rid); });
    map.querySelectorAll('.rline').forEach(function (l) { l.classList.toggle('on', lids.indexOf(l.dataset.id) > -1); });
    svg.querySelectorAll('path').forEach(function (p) { p.classList.toggle('on', p.dataset.r === rid); });
  }
  map.querySelectorAll('.reqcard').forEach(function (q) {
    var ids = (q.dataset.ev || '').split(',').filter(Boolean);
    var on = function () { focus(q.dataset.id, ids); }, off = function () { focus(null, []); };
    q.addEventListener('mouseenter', on); q.addEventListener('focus', on);
    q.addEventListener('mouseleave', off); q.addEventListener('blur', off);
  });
  document.querySelectorAll('.mapfilters button').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('.mapfilters button').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
      var f = b.dataset.f;
      map.querySelectorAll('.reqcard').forEach(function (q) {
        var must = q.closest('ol') === map.querySelectorAll('.reqs')[0];
        q.hidden = (f === 'must' && !must) || (f === 'gap' && !q.classList.contains('v-gap'));
      });
      draw();
    });
  });
  var t; addEventListener('resize', function () { clearTimeout(t); t = setTimeout(draw, 80); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw); else draw();
  draw();
})();
