/*
 * The planner's itinerary, New look (templates/new/manage/trip.html). Pressing a day opens its plan in the day panel,
 * which slides out from behind the itinerary and sits beside it (on a phone, over the whole screen), and lights the day
 * on the map (js/trip-map.js), framed in the room left beside the two. In the panel,
 * Add (transport, an activity or a stay) and each plan's Edit open their forms in the panel itself (?panel=1, the New
 * look's frame without its bars); when a form is done, js/panel-done.js says so and the page comes back with that day
 * open (?day=N), showing the change. The day before and after are a press away; Escape or the cross closes the panel.
 * The Calendar pages use the same panel (a date's button opens it): the planner's with its forms, the public one read
 * only, with no forms. Moving plans within a day is js/day-moves.js, which redraws a day's row and panel (so presses are listened for here
 * on the page, not on each button) and asks window.plannerDays which day is open.
 */
(function () {
  "use strict";

  var panel = document.getElementById("day-panel");
  if (!panel) return;
  var root = document.documentElement;
  var frameBox = panel.querySelector("[data-panel-frame]");
  var frame = panel.querySelector("[data-panel-iframe]");
  var frameTitle = panel.querySelector("[data-panel-title]");
  var tripUrl = panel.getAttribute("data-trip-url");
  var current = null;

  function openers() { return Array.prototype.slice.call(document.querySelectorAll("[data-open-day]")); }
  function plan(day) { return panel.querySelector('[data-day-plan="' + day + '"]'); }
  function onMap(day) { if (window.tripMap && day) window.tripMap.highlightDay(day, true); }

  function rememberDay(day) {   // ?day=N, so a reload (or a link) opens the same day
    try {
      var url = new URL(window.location.href);
      if (day) url.searchParams.set("day", day); else url.searchParams.delete("day");
      window.history.replaceState(window.history.state, "", url);
    } catch (e) { /* the address just stays as it was */ }
  }

  // ---- Add: a menu of transport, an activity or a stay ----
  function closeMenus(except) {
    panel.querySelectorAll("[data-add-toggle]").forEach(function (button) {
      if (button === except) return;
      button.setAttribute("aria-expanded", "false");
      var menu = document.getElementById(button.getAttribute("aria-controls"));
      if (menu) menu.hidden = true;
    });
  }

  function toggleMenu(button) {
    var menu = document.getElementById(button.getAttribute("aria-controls"));
    var open = button.getAttribute("aria-expanded") !== "true";
    closeMenus(button);
    button.setAttribute("aria-expanded", open ? "true" : "false");
    menu.hidden = !open;
    if (open) menu.querySelector("a").focus();
  }

  panel.addEventListener("keydown", function (event) {
    var menu = event.target.closest(".n-add__menu");
    if (!menu) return;
    var button = menu.parentNode.querySelector("[data-add-toggle]");
    var options = Array.prototype.slice.call(menu.querySelectorAll("a"));
    var at = options.indexOf(document.activeElement);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      options[(at + (event.key === "ArrowDown" ? 1 : options.length - 1)) % options.length].focus();
    } else if (event.key === "Escape") {
      event.stopPropagation();
      closeMenus();
      button.focus();
    }
  });

  document.addEventListener("click", function (event) {
    if (!event.target.closest(".n-add")) closeMenus();
  });

  // ---- The forms, inside the panel ----
  function copyScheme() {   // light or dark as the itinerary, also when it changes while a form is open
    if (!frame) return;
    try {
      var doc = frame.contentDocument && frame.contentDocument.documentElement;
      if (!doc) return;
      ["data-theme", "data-scheme"].forEach(function (name) {
        var value = root.getAttribute(name);
        if (value) doc.setAttribute(name, value); else doc.removeAttribute(name);
      });
    } catch (e) { /* not this site's page */ }
  }

  function showForm(link) {
    closeMenus();
    frameTitle.textContent = link.getAttribute("data-title") || "";
    frame.setAttribute("title", link.getAttribute("data-title") || "Form");
    frame.src = link.href;
    if (current) plan(current).hidden = true;
    frameBox.hidden = false;
    panel.classList.add("is-form");
    frameBox.querySelector("[data-panel-back]").focus();
  }

  function hideForm() {
    if (!frameBox || frameBox.hidden) return;
    frameBox.hidden = true;
    panel.classList.remove("is-form");
    frame.removeAttribute("src");
    if (current) plan(current).hidden = false;
  }

  if (frame) frame.addEventListener("load", function () {
    copyScheme();
    try {   // a link inside a form that leads elsewhere in the planner (no ?panel=1 any more): go there, as the whole page
      var where = frame.contentWindow.location;
      if (where.href !== "about:blank" && !new URLSearchParams(where.search).has("panel") && where.pathname.indexOf("/panel-done/") < 0) {
        window.location.assign(where.href);
      }
    } catch (e) { /* another site's page: leave it */ }
  });
  if (frame) new MutationObserver(copyScheme).observe(root, { attributes: true, attributeFilter: ["data-theme", "data-scheme"] });

  window.addEventListener("message", function (event) {   // js/panel-done.js: saved, deleted or left
    if (event.origin !== window.location.origin || !event.data || event.data.type !== "planner:panel-done") return;
    var day = /^\d+$/.test(event.data.day || "") ? event.data.day : current;
    window.location.replace(tripUrl + (day ? "?day=" + day : ""));
  });

  panel.addEventListener("click", function (event) {
    var toggle = event.target.closest("[data-add-toggle]");
    if (toggle) { toggleMenu(toggle); return; }
    var link = event.target.closest("[data-panel-form]");
    if (link && frameBox && !event.metaKey && !event.ctrlKey && !event.shiftKey && event.button === 0) {
      event.preventDefault();
      showForm(link);
      return;
    }
    if (event.target.closest("[data-panel-back]")) {
      hideForm();
      var title = current && plan(current).querySelector(".n-dayp__title");
      if (title) title.focus();
      return;
    }
    var step = event.target.closest("[data-step-day]");
    if (step) { openDay(step.getAttribute("data-step-day")); return; }
    if (event.target.closest("[data-close-day]")) closeDay();
  });

  // ---- Opening and closing a day ----
  var closing = null;

  function markOpen() {   // the open day's row in the itinerary (again, after js/day-moves.js redraws it)
    openers().forEach(function (button) {
      var on = button.getAttribute("data-open-day") === current;
      button.setAttribute("aria-expanded", on ? "true" : "false");
      var row = button.closest(".n-itin__day, .cal__cell");   // its row in the itinerary, or its date on the Calendar
      if (row) row.classList.toggle("is-open", on);
    });
  }

  function still() {   // less motion asked for, here or in the Hub's Animations choice
    return root.getAttribute("data-motion") === "off" || (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function afterMotion(then) {   // once the panel has slid into place (at once if there is no motion)
    if (still()) { then(); return; }
    var done = false, finish = function () { if (!done) { done = true; panel.removeEventListener("animationend", onEnd); then(); } };
    var onEnd = function (event) { if (event.target === panel) finish(); };
    panel.addEventListener("animationend", onEnd);
    window.setTimeout(finish, 520);
  }

  function openDay(day, focus) {
    var section = plan(day);
    if (!section) return;
    var wasOpen = !panel.hidden && !closing;
    if (closing) { window.clearTimeout(closing); closing = null; panel.classList.remove("is-closing"); }
    closeMenus();
    hideForm();
    panel.querySelectorAll("[data-day-plan]").forEach(function (other) { other.hidden = other !== section; });
    panel.hidden = false;
    document.body.classList.add("has-day-panel");
    current = String(day);
    markOpen();
    section.scrollTop = 0;
    rememberDay(current);
    if (focus !== false) section.querySelector(".n-dayp__title").focus({ preventScroll: true });
    if (wasOpen) onMap(current); else afterMotion(function () { if (current === String(day)) onMap(current); });
  }

  function closeDay() {
    if (panel.hidden || closing) return;
    var day = current;
    closeMenus();
    current = null;
    markOpen();
    rememberDay(null);
    panel.classList.add("is-closing");
    var finish = function () {   // slid back behind the itinerary: gone
      closing = null;
      panel.classList.remove("is-closing");
      hideForm();
      panel.hidden = true;
      document.body.classList.remove("has-day-panel");
      onMap(day);   // fitted again, now that the panel is out of the way
    };
    closing = window.setTimeout(finish, still() ? 0 : 290);
    var back = document.querySelector('[data-open-day="' + day + '"]');
    if (back) back.focus({ preventScroll: true });
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-open-day]");
    if (!button) return;
    var day = button.getAttribute("data-open-day");
    if (day === current && !panel.hidden) { closeDay(); return; }
    openDay(day);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !panel.hidden && !event.defaultPrevented) closeDay();
  });

  if (panel.getAttribute("data-open")) {   // ?day=N: come back to the day
    openDay(panel.getAttribute("data-open"), false);
    var row = document.getElementById("day-" + current);
    if (row) row.scrollIntoView({ block: "center" });
  }

  window.plannerDays = { current: function () { return current; }, markOpen: markOpen, csrf: function () {
    var input = panel.querySelector("input[name=csrfmiddlewaretoken]");
    return input ? input.value : "";
  } };
})();
