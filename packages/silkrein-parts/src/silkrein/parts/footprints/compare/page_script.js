(function () {
  "use strict";
  var data = JSON.parse(document.getElementById("chart-data").textContent);
  var SVG = "http://www.w3.org/2000/svg";
  function part(v, low, high, log) {
    return log ? Math.log(v / low) / Math.log(high / low) : (v - low) / (high - low);
  }
  function swatch(s) {
    var svg = document.createElementNS(SVG, "svg"), line = document.createElementNS(SVG, "line");
    svg.setAttribute("viewBox", "0 0 16 10");
    line.setAttribute("x1", "0"); line.setAttribute("x2", "16");
    line.setAttribute("y1", "5"); line.setAttribute("y2", "5");
    line.setAttribute("class", "line c" + s.slot);
    if (s.dash) { line.setAttribute("stroke-dasharray", s.dash); }
    svg.appendChild(line);
    return svg;
  }
  Array.prototype.forEach.call(document.querySelectorAll("svg[data-chart]"), function (svg) {
    var chart = data[+svg.dataset.chart], box = svg.parentNode, d = svg.dataset;
    var tip = box.querySelector(".tip"), cross = svg.querySelector(".cross");
    var x0 = +d.x0, x1 = +d.x1, wide = svg.viewBox.baseVal.width, at = -1;
    var xs = chart.x.map(function (v) {
      return x0 + part(v, +d.low, +d.high, d.log === "1") * (x1 - x0);
    });
    function show(i) {
      at = Math.max(0, Math.min(xs.length - 1, i));
      cross.setAttribute("x1", xs[at]); cross.setAttribute("x2", xs[at]);
      cross.style.visibility = "visible";
      tip.replaceChildren();
      var head = document.createElement("b");
      head.textContent = chart.x_text[at];
      tip.appendChild(head);
      chart.series.forEach(function (s) {
        var row = document.createElement("div"), name = document.createElement("span"),
          value = document.createElement("span");
        name.textContent = s.name;
        value.textContent = s.read[at];
        row.append(swatch(s), name, value);
        tip.appendChild(row);
      });
      tip.style.visibility = "visible";
      var px = xs[at] / wide * svg.clientWidth, w = tip.offsetWidth;
      tip.style.left = Math.max(0, px + 12 + w > svg.clientWidth ? px - w - 12 : px + 12) + "px";
    }
    function hide() { tip.style.visibility = cross.style.visibility = "hidden"; at = -1; }
    svg.addEventListener("pointermove", function (e) {
      var r = svg.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * wide, best = 0;
      if (x < x0 - 8 || x > x1 + 8) { hide(); return; }
      xs.forEach(function (v, i) { if (Math.abs(v - x) < Math.abs(xs[best] - x)) { best = i; } });
      show(best);
    });
    svg.addEventListener("pointerleave", hide);
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { hide(); }
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") { return; }
      e.preventDefault();
      show(at < 0 ? 0 : at + (e.key === "ArrowRight" ? 1 : -1));
    });
  });
}());
