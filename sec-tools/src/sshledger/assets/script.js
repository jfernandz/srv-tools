// Tooltips for the chart marks ([data-tip]): on hover and on keyboard focus;
// on a touch screen, on a tap: the tip stays up until the next tap
// elsewhere, and a mark that is a link (a country on the map) takes a
// first tap to show its tip and a second one to follow it.
// The text only ever goes through textContent: it can hold attacker data.
(function () {
  "use strict";
  var tip = document.getElementById("tip");
  if (!tip) return;
  var current = null;
  var touch = false, armed = null;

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

  document.addEventListener("pointerdown", function (e) {
    touch = e.pointerType !== "mouse";
    if (touch && !target(e)) { hide(); armed = null; }
  }, true);
  document.addEventListener("click", function (e) {
    if (!touch) return;
    var el = target(e);
    if (!el || !e.target.closest("a[href]")) return;
    if (armed !== el) {
      e.preventDefault();
      armed = el;
      show(el, e.clientX, e.clientY);
    } else {
      armed = null;
    }
  }, true);
  document.addEventListener("pointerover", function (e) {
    var el = target(e);
    if (el) show(el, e.clientX, e.clientY);
  });
  document.addEventListener("pointermove", function (e) {
    if (current && target(e) === current) place(e.clientX, e.clientY);
  });
  document.addEventListener("pointerout", function (e) {
    if (e.pointerType !== "mouse") return;     // a tap leaves the tip up
    if (current && !current.contains(e.relatedTarget)) hide();
  });
  document.addEventListener("focusin", function (e) {
    if (touch) return;                         // the tap already showed it
    var el = target(e);
    if (!el) return;
    var r = el.getBoundingClientRect();
    show(el, r.left + r.width / 2, r.top);
  });
  document.addEventListener("focusout", function () { if (!touch) hide(); });
  document.addEventListener("keydown", function (e) {
    touch = false;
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
    // no text selection while dragging (the click still happens)
    cols.addEventListener("mousedown", function (e) { if (e.button === 0) e.preventDefault(); });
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

// Map zoom: changes the SVG viewBox. Buttons, Ctrl + wheel (a trackpad
// pinch sends that too), double-click, a box drawn with the mouse,
// two-finger pinch; the middle button, Shift + drag or one finger move the
// map once zoomed in. Dots and borders keep their size on screen; a drag
// never counts as a click on a country.
(function () {
  "use strict";
  var MAX = 32, STEP = 1.6;

  function setup(fig) {
    var svg = fig.querySelector("svg");
    var vb0 = svg.viewBox.baseVal;
    var W = vb0.width, H = vb0.height;
    var view = { x: 0, y: 0, k: 1 };          // top-left in map units, zoom factor
    var dots = Array.prototype.slice.call(svg.querySelectorAll(".place"));
    var labels = Array.prototype.slice.call(svg.querySelectorAll(".plabel")).map(function (t) {
      return { el: t, x: +t.getAttribute("x"), y: +t.getAttribute("y"), r: +t.getAttribute("data-r"),
               n: t.textContent.length };
    });
    var LABEL_FROM = 2, LABEL_PX = 11;

    // City names once zoomed in: biggest places first, a name is left out
    // when it would overlap one already shown. Sizes in map units, so the
    // text stays LABEL_PX on screen whatever the zoom.
    function layoutLabels(f) {
      var rw = svg.getBoundingClientRect().width;
      var on = view.k >= LABEL_FROM && rw > 0;
      var upx = W / view.k / (rw || 1);           // map units per screen pixel
      var fs = LABEL_PX * upx, pad = 2 * upx;
      var x0 = view.x, x1 = view.x + W / view.k, y0 = view.y, y1 = view.y + H / view.k;
      var placed = [];
      labels.forEach(function (l) {
        var show = false;
        if (on && l.x >= x0 && l.x <= x1 && l.y >= y0 && l.y <= y1) {
          var r = l.r / f;
          var bx = l.x + r + 3 * upx, by = l.y - fs * 0.55;
          var b = { a: bx - pad, b: by - pad, c: bx + l.n * fs * 0.56 + pad, d: by + fs * 1.1 + pad };
          show = !placed.some(function (o) { return b.a < o.c && b.c > o.a && b.b < o.d && b.d > o.b; });
          if (show) {
            placed.push(b);
            l.el.setAttribute("x", bx.toFixed(2));
            l.el.setAttribute("font-size", fs.toFixed(2));
            l.el.setAttribute("stroke-width", (fs * 0.3).toFixed(2));
          }
        }
        if (show) l.el.removeAttribute("display");
        else l.el.setAttribute("display", "none");
      });
    }
    var ctl = fig.querySelector(".mapctl"), hint = fig.querySelector(".maphint");
    if (ctl) ctl.hidden = false;
    if (hint) hint.hidden = false;

    function apply() {
      var w = W / view.k, h = H / view.k;
      view.x = Math.max(0, Math.min(W - w, view.x));
      view.y = Math.max(0, Math.min(H - h, view.y));
      svg.setAttribute("viewBox", view.x.toFixed(2) + " " + view.y.toFixed(2) + " " +
                       w.toFixed(2) + " " + h.toFixed(2));
      // dots grow a little when zooming in, not k times
      var f = Math.pow(view.k, 0.85);
      dots.forEach(function (d) { d.setAttribute("r", (d.getAttribute("data-r") / f).toFixed(2)); });
      layoutLabels(f);
      fig.classList.toggle("zoomed", view.k > 1.001);
    }
    // the map point under a client position
    function at(cx, cy) {
      var r = svg.getBoundingClientRect();
      return { x: view.x + (cx - r.left) / r.width * W / view.k,
               y: view.y + (cy - r.top) / r.height * H / view.k,
               fx: (cx - r.left) / r.width, fy: (cy - r.top) / r.height };
    }
    // zoom to k keeping the map point p under the same screen fraction
    function zoomAt(k, p) {
      k = Math.max(1, Math.min(MAX, k));
      view.k = k;
      view.x = p.x - p.fx * W / k;
      view.y = p.y - p.fy * H / k;
      apply();
    }
    function center() {
      return { x: view.x + W / view.k / 2, y: view.y + H / view.k / 2, fx: 0.5, fy: 0.5 };
    }

    // Full screen: the browser's (and landscape on phones that allow it),
    // or, where there is none (iPhone), the map over the whole page. The
    // tooltip moves into the map meanwhile: in the browser's full screen
    // only the map is drawn.
    var tipEl = document.getElementById("tip");
    var fullBtn = ctl && ctl.querySelector('[data-zoom="full"]');
    function setFull(on) {
      fig.classList.toggle("full", on);
      document.documentElement.classList.toggle("mapfull", on);
      if (tipEl) (on ? fig : document.body).appendChild(tipEl);
      if (fullBtn) {
        fullBtn.setAttribute("aria-pressed", on ? "true" : "false");
        fullBtn.title = on ? "Exit full screen" : "Full screen";
        fullBtn.setAttribute("aria-label", fullBtn.title);
      }
      apply();
    }
    function toggleFull() {
      if (fig.classList.contains("full")) {
        if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(function () {});
        setFull(false);
        return;
      }
      setFull(true);
      if (fig.requestFullscreen) {
        fig.requestFullscreen().then(function () {
          if (screen.orientation && screen.orientation.lock) {
            screen.orientation.lock("landscape").catch(function () {});
          }
        }).catch(function () {});
      }
    }
    document.addEventListener("fullscreenchange", function () {
      if (!document.fullscreenElement && fig.classList.contains("full")) setFull(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && fig.classList.contains("full") && !document.fullscreenElement) setFull(false);
    });

    if (ctl) ctl.addEventListener("click", function (e) {
      var b = e.target.closest("button");
      if (!b) return;
      var z = b.getAttribute("data-zoom");
      if (z === "full") toggleFull();
      else if (z === "in") zoomAt(view.k * STEP, center());
      else if (z === "out") zoomAt(view.k / STEP, center());
      else { view = { x: 0, y: 0, k: 1 }; apply(); }
    });
    svg.addEventListener("wheel", function (e) {
      if (!e.ctrlKey && !e.metaKey) return;       // plain wheel scrolls the page
      e.preventDefault();
      zoomAt(view.k * Math.exp(-e.deltaY * 0.0025), at(e.clientX, e.clientY));
    }, { passive: false });
    svg.addEventListener("dblclick", function (e) {
      e.preventDefault();
      zoomAt(view.k * (e.shiftKey ? 1 / STEP : STEP), at(e.clientX, e.clientY));
    });

    // Mouse: dragging with the left button draws a box and zooms into it;
    // the middle button, or Shift + left, moves the map once zoomed in.
    // Touch: one finger moves the map once zoomed in, two pinch.
    var pts = {}, start = null, moved = false;
    var box = document.createElement("div");
    box.className = "mapbox";
    box.hidden = true;
    fig.appendChild(box);
    function list() { return Object.keys(pts).map(function (k) { return pts[k]; }); }
    function snapshot(mode) {
      var l = list();
      if (l.length === 2) {
        var mx = (l[0].x + l[1].x) / 2, my = (l[0].y + l[1].y) / 2;
        start = { mode: "pinch", d: Math.hypot(l[0].x - l[1].x, l[0].y - l[1].y) || 1,
                  k: view.k, p: at(mx, my) };
      } else if (l.length === 1) {
        start = { mode: mode || "pan", cx: l[0].x, cy: l[0].y, x: view.x, y: view.y };
      } else {
        start = null;
      }
    }
    // left: no text selection while drawing a box (a click on a country still
    // happens); middle: no autoscroll
    svg.addEventListener("mousedown", function (e) { if (e.button <= 1) e.preventDefault(); });
    svg.addEventListener("pointerdown", function (e) {
      var mouse = e.pointerType === "mouse";
      if (mouse && e.button !== 0 && e.button !== 1) return;
      if (!mouse && e.button !== 0) return;
      pts[e.pointerId] = { x: e.clientX, y: e.clientY };
      moved = false;
      snapshot(mouse && e.button === 0 && !e.shiftKey ? "box" : "pan");
    });
    function showBox(x0, y0, x1, y1) {
      var f = fig.getBoundingClientRect(), r = svg.getBoundingClientRect();
      var l = Math.max(r.left, Math.min(x0, x1)), t = Math.max(r.top, Math.min(y0, y1));
      var rr = Math.min(r.right, Math.max(x0, x1)), b = Math.min(r.bottom, Math.max(y0, y1));
      box.style.left = (l - f.left) + "px";
      box.style.top = (t - f.top) + "px";
      box.style.width = Math.max(0, rr - l) + "px";
      box.style.height = Math.max(0, b - t) + "px";
      box.hidden = false;
    }
    svg.addEventListener("pointermove", function (e) {
      if (!pts[e.pointerId] || !start) return;
      pts[e.pointerId] = { x: e.clientX, y: e.clientY };
      var l = list();
      if (start.mode === "pinch" && l.length === 2) {
        var d = Math.hypot(l[0].x - l[1].x, l[0].y - l[1].y);
        var p = start.p, r = svg.getBoundingClientRect();
        p.fx = ((l[0].x + l[1].x) / 2 - r.left) / r.width;
        p.fy = ((l[0].y + l[1].y) / 2 - r.top) / r.height;
        zoomAt(start.k * d / start.d, p);
        moved = true;
        return;
      }
      if (start.mode === "pinch") return;
      var dx = e.clientX - start.cx, dy = e.clientY - start.cy;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      if (start.mode === "box") {
        if (!moved) svg.setPointerCapture(e.pointerId);
        moved = true;
        showBox(start.cx, start.cy, e.clientX, e.clientY);
      } else if (view.k > 1.001) {
        if (!moved) svg.setPointerCapture(e.pointerId);
        moved = true;
        fig.classList.add("panning");
        var rr = svg.getBoundingClientRect();
        view.x = start.x - dx / rr.width * W / view.k;
        view.y = start.y - dy / rr.height * H / view.k;
        apply();
      }
    });
    // zoom so the box drawn between two client points fills the map
    function zoomToBox(x0, y0, x1, y1) {
      if (Math.abs(x1 - x0) < 12 && Math.abs(y1 - y0) < 12) return;   // too small: a slip
      var a = at(Math.min(x0, x1), Math.min(y0, y1)), b = at(Math.max(x0, x1), Math.max(y0, y1));
      var bw = Math.max(b.x - a.x, 1e-6), bh = Math.max(b.y - a.y, 1e-6);
      var k = Math.max(1, Math.min(MAX, Math.min(W / bw, H / bh)));
      view.k = k;
      view.x = (a.x + b.x) / 2 - W / k / 2;
      view.y = (a.y + b.y) / 2 - H / k / 2;
      apply();
    }
    function up(e) {
      if (!pts[e.pointerId]) return;
      if (start && start.mode === "box" && moved && e.type === "pointerup") {
        zoomToBox(start.cx, start.cy, e.clientX, e.clientY);
      }
      box.hidden = true;
      delete pts[e.pointerId];
      fig.classList.remove("panning");
      snapshot();
    }
    svg.addEventListener("pointerup", up);
    svg.addEventListener("pointercancel", up);
    // after a drag or a pinch the click that follows is not a click on a country
    svg.addEventListener("click", function (e) {
      if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; }
    }, true);
    apply();
  }

  Array.prototype.forEach.call(document.querySelectorAll("figure.map"), setup);
})();
