// Tooltips for the chart marks ([data-tip]): on hover and on keyboard focus.
// The text only ever goes through textContent: it can hold attacker data.
(function () {
  "use strict";
  var tip = document.getElementById("tip");
  if (!tip) return;
  var current = null;

  function show(el, x, y) {
    var lines = (el.getAttribute("data-tip") || "").split("\n");
    tip.textContent = "";
    var head = document.createElement("b");
    head.textContent = lines[0];
    tip.appendChild(head);
    if (lines.length > 1) tip.appendChild(document.createTextNode(lines.slice(1).join("\n")));
    tip.hidden = false;
    current = el;
    place(x, y);
  }

  function place(x, y) {
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var vw = document.documentElement.clientWidth;
    var left = Math.min(Math.max(8, x - w / 2), vw - w - 8);
    var top = y - h - 12;
    if (top < 8) top = y + 16;
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  }

  function hide() {
    tip.hidden = true;
    current = null;
  }

  function target(e) {
    return e.target.closest ? e.target.closest("[data-tip]") : null;
  }

  document.addEventListener("pointerover", function (e) {
    var el = target(e);
    if (el) show(el, e.clientX, e.clientY);
  });
  document.addEventListener("pointermove", function (e) {
    if (current && target(e) === current) place(e.clientX, e.clientY);
  });
  document.addEventListener("pointerout", function (e) {
    if (current && !current.contains(e.relatedTarget)) hide();
  });
  document.addEventListener("focusin", function (e) {
    var el = target(e);
    if (!el) return;
    var r = el.getBoundingClientRect();
    show(el, r.left + r.width / 2, r.top);
  });
  document.addEventListener("focusout", hide);
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") hide();
  });
  window.addEventListener("scroll", hide, { passive: true });
})();

// Zoom: dragging over the bars of a chart with data-zoom selects a range of
// them, clicking one bar (a day or a week) selects it; either opens the page
// for that range (?from=&to=), so every figure on it follows. Back undoes it.
(function () {
  "use strict";
  var DRAG_PX = 5;

  function setup(chart) {
    var cols = chart.querySelector(".cols");
    var brush = chart.querySelector(".brush");
    var bars = Array.prototype.slice.call(cols.querySelectorAll(".col"));
    if (!bars.length || !brush) return;
    var down = null, dragging = false;

    function index(clientX) {
      var r = cols.getBoundingClientRect();
      var i = Math.floor((clientX - r.left) / r.width * bars.length);
      return Math.max(0, Math.min(bars.length - 1, i));
    }
    function go(i0, i1) {
      var a = Math.min(i0, i1), b = Math.max(i0, i1);
      var base = chart.getAttribute("data-zoom");
      var q = "from=" + encodeURIComponent(bars[a].getAttribute("data-from")) +
              "&to=" + encodeURIComponent(bars[b].getAttribute("data-to"));
      location.href = base + (base.indexOf("?") < 0 ? "?" : "&") + q;
    }
    function show(i0, i1) {
      var a = Math.min(i0, i1), b = Math.max(i0, i1);
      var r = cols.getBoundingClientRect();
      var w = r.width / bars.length;
      brush.style.left = (a * w) + "px";
      brush.style.width = ((b - a + 1) * w) + "px";
      brush.hidden = false;
    }
    function end(e) {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", cancel);
      var was = dragging, start = down;
      down = null;
      dragging = false;
      brush.hidden = true;
      if (start === null) return;
      if (was) {
        go(start.i, index(e.clientX));
      } else if ((bars[start.i].getAttribute("data-from") || "").indexOf("T") < 0) {
        go(start.i, start.i);   // a click on a day or a week; an hour is as far as it goes
      }
    }
    function cancel() {
      down = null;
      dragging = false;
      brush.hidden = true;
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", cancel);
    }
    function move(e) {
      if (down === null) return;
      if (!dragging && Math.abs(e.clientX - down.x) < DRAG_PX) return;
      dragging = true;
      show(down.i, index(e.clientX));
    }
    cols.addEventListener("pointerdown", function (e) {
      if (e.button !== 0) return;
      down = { x: e.clientX, i: index(e.clientX) };
      dragging = false;
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", end);
      document.addEventListener("pointercancel", cancel);
    });
    // keyboard: Enter on a focused bar zooms to it
    cols.addEventListener("keydown", function (e) {
      if (e.key !== "Enter") return;
      var i = bars.indexOf(e.target);
      if (i >= 0 && (bars[i].getAttribute("data-from") || "").indexOf("T") < 0) go(i, i);
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll(".barchart[data-zoom]"), setup);
})();
