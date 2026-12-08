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
