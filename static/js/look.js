/*
 * The planner's look (one since 5 Dec 2026, when the Original was removed): it follows the Hub's Animations choice
 * ([data-motion]: Off keeps it still) and lights a panel softly where the mouse pointer is ([data-light]: --mx, --my).
 */
(function () {
  "use strict";

  var root = document.documentElement;
  if (window.HubKit && window.HubKit.onMotion) window.HubKit.onMotion(function (motion) { root.setAttribute("data-motion", motion); });

  var lit = null, frame = 0, at = null;
  document.addEventListener("pointermove", function (event) {
    if (event.pointerType !== "mouse") return;
    at = event;
    if (frame) return;
    frame = requestAnimationFrame(function () {
      frame = 0;
      var card = at.target.closest && at.target.closest("[data-light]");
      if (lit && lit !== card) { lit.style.removeProperty("--mx"); lit.style.removeProperty("--my"); }
      lit = card;
      if (!card) return;
      var box = card.getBoundingClientRect();
      card.style.setProperty("--mx", (at.clientX - box.left).toFixed(0) + "px");
      card.style.setProperty("--my", (at.clientY - box.top).toFixed(0) + "px");
    });
  }, { passive: true });
})();
