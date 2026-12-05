/*
 * A form in the itinerary's day panel is done (saved, deleted or left): tell the itinerary around it (js/itinerary.js),
 * which shows the day again with the change. Opened on its own, go back to the itinerary instead.
 */
(function () {
  "use strict";
  var script = document.currentScript;
  var back = script.getAttribute("data-back");
  if (window.parent !== window) {
    try {
      window.parent.postMessage({ type: "planner:panel-done", day: script.getAttribute("data-day") }, window.location.origin);
      return;
    } catch (e) { /* not ours to tell: go there instead */ }
  }
  window.location.replace(back);
})();
