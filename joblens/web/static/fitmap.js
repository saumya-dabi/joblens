/* JD Fit wire map + report gauge (progressive enhancement; CSP-safe: external file, no inline handlers).
   The inline citation under each requirement (.cite-inline) is always in the HTML and is the source of truth;
   above 860px this draws one cubic wire from each credited requirement card to the resume line it cites
   (solid green = strong, dashed ochre = partial, gaps draw none), traces a requirement on hover/focus, and wires
   the All / Must-haves / Gaps filters. Re-runs after HTMX swaps the report in (the page polls while the AI runs),
   on resize (debounced) and once the fonts have loaded. */
(function () {
  "use strict";

  function ids(el) { return (el.getAttribute("data-ev") || "").split(",").filter(Boolean); }

  function draw(map) {
    var svg = map.querySelector("svg.wires");
    if (!svg || getComputedStyle(svg).display === "none") return;
    var mb = map.getBoundingClientRect(), NS = "http://www.w3.org/2000/svg";
    svg.setAttribute("viewBox", "0 0 " + mb.width + " " + mb.height);
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    map.querySelectorAll(".reqcard").forEach(function (q) {
      if (q.hidden || q.classList.contains("v-gap")) return;
      var a = q.getBoundingClientRect(), cls = q.classList.contains("v-strong") ? "strong" : "partial";
      ids(q).forEach(function (id) {
        var l = map.querySelector('.rline[data-id="' + id + '"]');
        if (!l) return;
        var b = l.getBoundingClientRect();
        var x1 = a.right - mb.left + 4, y1 = a.top + a.height / 2 - mb.top;
        var x2 = b.left - mb.left - 4, y2 = b.top + 23 - mb.top, dx = (x2 - x1) * 0.55;
        var p = document.createElementNS(NS, "path");
        p.setAttribute("class", cls);
        p.setAttribute("data-r", q.getAttribute("data-id"));
        p.setAttribute("data-l", id);
        p.setAttribute("d", "M" + x1 + "," + y1 + " C" + (x1 + dx) + "," + y1 + " " + (x2 - dx) + "," + y2 + " " + x2 + "," + y2);
        svg.appendChild(p);
      });
    });
    map.classList.add("wired");
  }

  function focus(map, rid, lids) {
    map.classList.toggle("focus", !!rid || lids.length > 0);
    map.querySelectorAll(".reqcard").forEach(function (q) {
      q.classList.toggle("on", rid ? q.getAttribute("data-id") === rid : ids(q).some(function (i) { return lids.indexOf(i) > -1; }));
    });
    map.querySelectorAll(".rline").forEach(function (l) { l.classList.toggle("on", lids.indexOf(l.getAttribute("data-id")) > -1); });
    map.querySelectorAll("svg.wires path").forEach(function (p) {
      p.classList.toggle("on", rid ? p.getAttribute("data-r") === rid : lids.indexOf(p.getAttribute("data-l")) > -1);
    });
  }

  function filters(map) {
    var panel = map.closest("section") || document;
    var group = panel.querySelector(".mapfilters");
    if (!group) return;
    group.hidden = false;
    var buttons = group.querySelectorAll("button[data-f]");
    buttons.forEach(function (b) {
      b.addEventListener("click", function () {
        var f = b.getAttribute("data-f");
        buttons.forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
        map.querySelectorAll(".reqcard").forEach(function (q) {
          q.hidden = (f === "must" && !q.hasAttribute("data-must")) || (f === "gap" && !q.classList.contains("v-gap"));
        });
        map.querySelectorAll(".reqs").forEach(function (ol) {
          var any = Array.prototype.some.call(ol.children, function (li) { return !li.hidden; });
          var label = ol.previousElementSibling;
          ol.hidden = !any;
          if (label && label.classList.contains("group-label")) label.hidden = !any;
        });
        draw(map);
      });
    });
  }

  function wire(map) {
    if (map.getAttribute("data-fitmap-ready")) return;
    map.setAttribute("data-fitmap-ready", "1");
    map.querySelectorAll(".reqcard").forEach(function (q) {
      var on = function () { focus(map, q.getAttribute("data-id"), ids(q)); };
      var off = function () { focus(map, null, []); };
      q.addEventListener("mouseenter", on); q.addEventListener("focus", on);
      q.addEventListener("mouseleave", off); q.addEventListener("blur", off);
    });
    map.querySelectorAll(".rline").forEach(function (l) {
      l.addEventListener("mouseenter", function () { focus(map, null, [l.getAttribute("data-id")]); });
      l.addEventListener("mouseleave", function () { focus(map, null, []); });
    });
    filters(map);
    draw(map);
  }

  /* gauge: the fill draws from 0 once and the numeral counts up (the final value is already in the HTML) */
  var still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  function gauge(g) {
    if (g.classList.contains("drawn")) return;
    if (still) { g.classList.add("drawn"); return; }
    var num = g.querySelector("[data-count]"), end = num ? parseInt(num.getAttribute("data-count"), 10) || 0 : 0;
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        g.classList.add("drawn");
        if (!num) return;
        var t0 = performance.now();
        (function step(t) {
          var k = Math.min(1, (t - t0) / 700), e = 1 - Math.pow(1 - k, 4);
          num.textContent = String(Math.round(end * e));
          if (k < 1) requestAnimationFrame(step);
        })(t0);
      });
    });
  }

  function all() {
    document.querySelectorAll("[data-fitmap]").forEach(wire);
    document.querySelectorAll(".biggauge[data-draw]").forEach(gauge);
  }
  function redraw() { document.querySelectorAll("[data-fitmap]").forEach(draw); }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", all); else all();
  document.addEventListener("htmx:afterSwap", all);
  var t;
  window.addEventListener("resize", function () { clearTimeout(t); t = setTimeout(redraw, 80); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(redraw);
  document.addEventListener("toggle", redraw, true);  // a <details> opening moves the lines (toggle doesn't bubble)
})();
