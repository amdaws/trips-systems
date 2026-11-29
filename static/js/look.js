/*
 * The Original / New switch in the header: which look the site has (css/look-new.css applies with <html data-look="new">).
 * The choice is kept in this browser as "planner:look". Inside the Hub, the Hub's kit (its data-keys) keeps it with the
 * person's account, so it follows them to their other devices. An inline script in the page head puts it on <html>
 * before the page draws, so it doesn't flash. Switching says "themechange", so the map repaints in the new colours.
 */
(function () {
  "use strict";

  var KEY = "planner:look";
  var root = document.documentElement;
  var group = document.querySelector(".look-switch");

  function current() { return root.getAttribute("data-look") === "new" ? "new" : "original"; }

  function mark() {
    if (!group) return;
    var look = current();
    group.querySelectorAll("[data-look-choice]").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-look-choice") === look));
    });
  }

  function paint(look) {
    if (look === "new") root.setAttribute("data-look", "new");
    else root.removeAttribute("data-look");
    mark();
    document.dispatchEvent(new CustomEvent("themechange", { detail: { dark: window.siteTheme ? window.siteTheme.isDark() : false } }));
    window.dispatchEvent(new Event("resize"));   // the itinerary's layout differs between the looks: maps measure themselves again
  }

  function use(look, save) {
    look = look === "new" ? "new" : "original";
    if (look === current()) return;
    if (save) {
      try {
        if (look === "new") localStorage.setItem(KEY, "new");
        else localStorage.removeItem(KEY);
      } catch (e) { /* private browsing: the choice lasts for this page only */ }
    }
    var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (save && !still && document.startViewTransition) {
      var fade = document.startViewTransition(function () { paint(look); });
      fade.ready.catch(function () { /* skipped: switched again before it finished, and that is fine */ });
    } else paint(look);
  }

  // The Hub's Animations choice (its corner menu): Off keeps the New look still (css/look-new.css, [data-motion]).
  if (window.HubKit && window.HubKit.onMotion) window.HubKit.onMotion(function (motion) { root.setAttribute("data-motion", motion); });

  // In the New look, a soft light follows the pointer across a card (--mx, --my in css/look-new.css).
  var lit = null, frame = 0, at = null;
  document.addEventListener("pointermove", function (event) {
    if (event.pointerType !== "mouse" || current() !== "new") return;
    at = event;
    if (frame) return;
    frame = requestAnimationFrame(function () {
      frame = 0;
      var card = at.target.closest && at.target.closest(".card");
      if (lit && lit !== card) { lit.style.removeProperty("--mx"); lit.style.removeProperty("--my"); }
      lit = card;
      if (!card) return;
      var box = card.getBoundingClientRect();
      card.style.setProperty("--mx", (at.clientX - box.left).toFixed(0) + "px");
      card.style.setProperty("--my", (at.clientY - box.top).toFixed(0) + "px");
    });
  }, { passive: true });

  window.addEventListener("storage", function (event) {   // another tab, or the Hub's copy from another device
    if (event.key === null || /(^|:)planner:look$/.test(event.key)) {
      var saved = null;
      try { saved = localStorage.getItem(KEY); } catch (e) { /* as above */ }
      use(saved, false);
    }
  });

  if (!group) return;
  group.hidden = false;
  mark();
  group.addEventListener("click", function (event) {
    var button = event.target.closest("[data-look-choice]");
    if (button) use(button.getAttribute("data-look-choice"), true);
  });
  group.addEventListener("keydown", function (event) {   // the arrow keys move the slider too
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    use(event.key === "ArrowRight" ? "new" : "original", true);
    var pressed = group.querySelector('[aria-pressed="true"]');
    if (pressed) pressed.focus();
  });
})();
