/* JD Fit evidence map wires (progressive enhancement; the map reads fine without it). Draws one curve from each
   credited requirement to the resume line it cites, and highlights a requirement's line on hover/focus.
   Re-draws after HTMX swaps the report in (the page polls while the AI step runs) and on resize. */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";

  function draw(map) {
    var svg = map.querySelector(".fm-wires");
    if (!svg || getComputedStyle(svg).display === "none") return;
    var mb = map.getBoundingClientRect();
    svg.setAttribute("viewBox", "0 0 " + mb.width + " " + mb.height);
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    map.querySelectorAll(".fm-req[data-ev]").forEach(function (q) {
      var id = q.getAttribute("data-ev");
      if (!id) return;
      var line = map.querySelector('.fm-line[data-line="' + id + '"]');
      if (!line) return;
      var a = q.getBoundingClientRect(), b = line.getBoundingClientRect();
      var x1 = a.right - mb.left, y1 = a.top + Math.min(a.height / 2, 28) - mb.top;
      var x2 = b.left - mb.left, y2 = b.top + Math.min(b.height / 2, 24) - mb.top, dx = (x2 - x1) / 2;
      var p = document.createElementNS(NS, "path");
      p.setAttribute("d", "M" + x1 + "," + y1 + " C" + (x1 + dx) + "," + y1 + " " + (x2 - dx) + "," + y2 + " " + x2 + "," + y2);
      p.setAttribute("class", q.classList.contains("fm-strong") ? "fm-w-strong" : "fm-w-partial");
      p.setAttribute("data-req", q.getAttribute("data-req"));
      p.setAttribute("data-line", id);
      svg.appendChild(p);
    });
  }

  function focus(map, reqs, lines) {
    var on = reqs.length > 0 || lines.length > 0;
    map.classList.toggle("fm-focus", on);
    map.querySelectorAll(".fm-req").forEach(function (q) { q.classList.toggle("fm-on", reqs.indexOf(q.getAttribute("data-req")) >= 0); });
    map.querySelectorAll(".fm-line").forEach(function (l) { l.classList.toggle("fm-on", lines.indexOf(l.getAttribute("data-line")) >= 0); });
    map.querySelectorAll(".fm-wires path").forEach(function (p) {
      p.classList.toggle("fm-on", reqs.indexOf(p.getAttribute("data-req")) >= 0 && lines.indexOf(p.getAttribute("data-line")) >= 0);
    });
  }

  function wire(map) {
    if (map.getAttribute("data-fitmap-ready")) return;
    map.setAttribute("data-fitmap-ready", "1");
    map.querySelectorAll(".fm-req").forEach(function (q) {
      var on = function () { var ev = q.getAttribute("data-ev"); focus(map, [q.getAttribute("data-req")], ev ? [ev] : []); };
      var off = function () { focus(map, [], []); };
      q.addEventListener("mouseenter", on); q.addEventListener("focus", on);
      q.addEventListener("mouseleave", off); q.addEventListener("blur", off);
    });
    map.querySelectorAll(".fm-line").forEach(function (l) {
      var id = l.getAttribute("data-line");
      l.addEventListener("mouseenter", function () {
        var reqs = [];
        map.querySelectorAll('.fm-req[data-ev="' + id + '"]').forEach(function (q) { reqs.push(q.getAttribute("data-req")); });
        focus(map, reqs, [id]);
      });
      l.addEventListener("mouseleave", function () { focus(map, [], []); });
    });
    draw(map);
  }

  function all() { document.querySelectorAll("[data-fitmap]").forEach(wire); }
  function redraw() { document.querySelectorAll("[data-fitmap]").forEach(draw); }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", all); else all();
  document.addEventListener("htmx:afterSwap", all);
  window.addEventListener("resize", redraw);
  document.addEventListener("toggle", redraw, true);  // <details> opening moves the lines (toggle doesn't bubble)
})();
