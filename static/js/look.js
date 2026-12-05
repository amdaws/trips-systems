/*
 * The Original / New switch in the header. The two looks are different pages (the New look has layouts of its own:
 * templates/new/, core/looks.py), so switching keeps the choice and fetches the page again in the other look:
 * - the choice is kept in this browser as "planner:look" (in the Hub, the Hub's kit keeps it with the person's account);
 * - the "planner_look" cookie tells the server which look to draw (_look_head.html puts it right on a device that has
 *   only just been given the choice by the account);
 * - where the browser can, the old page cross-fades into the new one (@view-transition in both looks' styles).
 * The New look also follows the Hub's Animations choice ([data-motion]) and lights a panel where the pointer is.
 */
(function () {
  "use strict";

  var KEY = "planner:look";
  var root = document.documentElement;
  var group = document.querySelector(".look-switch");

  function current() { return root.getAttribute("data-look") === "new" ? "new" : "original"; }

  function remember(look) {
    try {
      if (look === "new") localStorage.setItem(KEY, "new");
      else localStorage.removeItem(KEY);
    } catch (e) { /* private browsing: the cookie still carries it */ }
    document.cookie = "planner_look=" + (look === "new" ? "new" : "") + ";path=" + (root.getAttribute("data-look-path") || "/") +
      ";max-age=" + (look === "new" ? 31536000 : 0) + ";samesite=lax" + (location.protocol === "https:" ? ";secure" : "");
  }

  function use(look) {
    look = look === "new" ? "new" : "original";
    if (look === current()) return;
    remember(look);
    root.setAttribute("data-look-going", look);   // _look_head.html: no page-to-page cross-fade into the other look
    if (group) {
      group.querySelectorAll("[data-look-choice]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-look-choice") === look)); });
      group.setAttribute("data-going", look);   // the thumb slides across while the page is fetched
    }
    try { sessionStorage.removeItem("planner:look-sync"); } catch (e) { /* as above */ }
    setTimeout(function () { location.replace(location.href); }, 180);
  }

  window.addEventListener("storage", function (event) {   // another tab, or the account's copy from another device
    if (root.hasAttribute("data-panel")) return;   // a form in the itinerary's day panel: its page follows the choice, not it
    if (event.key !== null && !/(^|:)planner:look$/.test(event.key)) return;
    var saved = null;
    try { saved = localStorage.getItem(KEY); } catch (e) { /* as above */ }
    if ((saved === "new" ? "new" : "original") !== current()) location.replace(location.href);
  });

  // The Hub's Animations choice (its corner menu): Off keeps the New look still ([data-motion]).
  if (window.HubKit && window.HubKit.onMotion) window.HubKit.onMotion(function (motion) { root.setAttribute("data-motion", motion); });

  // In the New look, a soft light follows the pointer across a panel ([data-light]: --mx, --my).
  if (current() === "new") {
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
  }

  if (!group) return;
  group.hidden = false;
  group.querySelectorAll("[data-look-choice]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-look-choice") === current())); });
  group.addEventListener("click", function (event) {
    var button = event.target.closest("[data-look-choice]");
    if (button) use(button.getAttribute("data-look-choice"));
  });
  group.addEventListener("keydown", function (event) {   // the arrow keys move the slider too
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    use(event.key === "ArrowRight" ? "new" : "original");
  });
})();
