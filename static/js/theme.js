/*
 * Light or dark. Until a choice is made the site follows the device's setting.
 * - The choice is put on <html data-theme> (light or dark; none for System). Inside the Hub the Hub's kit does that, for
 *   every app at once, keeps the choice with the person's account and says so with a "hubtheme" event. Outside the Hub
 *   the choice is remembered in this browser, and an inline script in the page head puts it back before the page draws.
 * - What that comes to, light or dark, is put on <html data-scheme> (_look_head.html does it first, before the page
 *   draws), which the New look's styles follow.
 * - A "themechange" event lets the maps recolour.
 * Where to choose: the Original look's header has a light/dark button (outside the Hub); the New look's top bar has
 * System, Light and Dark (in the Hub too, where it is the same choice as the Hub's corner menu).
 */
(function () {
  "use strict";

  var root = document.documentElement;
  var button = document.getElementById("theme-toggle");
  var group = document.querySelector(".n-theme");
  var deviceDark = window.matchMedia("(prefers-color-scheme: dark)");
  var kit = window.HubKit && window.HubKit.setTheme ? window.HubKit : null;   // in the Hub: its choice, for every app
  var metas = Array.prototype.slice.call(document.querySelectorAll('meta[name="theme-color"]'));
  metas.forEach(function (meta) { meta.dataset.auto = meta.getAttribute("content"); });

  function chosen() {
    var theme = kit ? kit.theme : root.getAttribute("data-theme");
    return theme === "light" || theme === "dark" ? theme : "auto";
  }

  function isDark() {
    var theme = chosen();
    return theme === "auto" ? deviceDark.matches : theme === "dark";
  }

  function paintBrowserBar() {
    var theme = chosen(), newLook = root.getAttribute("data-look") === "new";
    metas.forEach(function (meta) {
      meta.setAttribute("content", newLook ? (isDark() ? "#08080a" : "#f6f3f2") : theme === "auto" ? meta.dataset.auto : theme === "dark" ? "#292929" : "#ffffff");
    });
  }

  function markChoice() {
    if (!group) return;
    var theme = chosen();
    group.querySelectorAll("[data-scheme-choice]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-scheme-choice") === theme)); });
  }

  // Light or dark has (maybe) changed: settle data-scheme, the browser bar and the switch, and tell the maps.
  function changed() {
    var scheme = isDark() ? "dark" : "light";
    var before = root.getAttribute("data-scheme");
    root.setAttribute("data-scheme", scheme);
    paintBrowserBar();
    markChoice();
    if (before !== scheme) document.dispatchEvent(new CustomEvent("themechange", { detail: { dark: scheme === "dark" } }));
  }

  function apply(theme) {
    if (kit) { kit.setTheme(theme); return; }   // the kit puts it on data-theme, saves it and fires "hubtheme"
    if (theme === "light" || theme === "dark") root.setAttribute("data-theme", theme);
    else root.removeAttribute("data-theme");
    try {
      if (theme === "light" || theme === "dark") localStorage.setItem("theme", theme);
      else localStorage.removeItem("theme");
    } catch (e) { /* private browsing: the choice lasts for this page only */ }
    changed();
  }

  window.siteTheme = { isDark: isDark, chosen: chosen, set: apply };
  changed();

  deviceDark.addEventListener("change", changed);   // System follows the device as it changes (e.g. at sunset)

  // The Hub's menu (or the switch here, through the kit) chose light, dark or System; another tab or device may have too.
  document.addEventListener("hubtheme", changed);

  document.addEventListener("themechange", paintBrowserBar);   // also when the look changes (js/look.js)

  if (group) {
    group.hidden = false;
    group.addEventListener("click", function (event) {
      var b = event.target.closest("[data-scheme-choice]");
      if (!b) return;
      var all = Array.prototype.slice.call(group.querySelectorAll("[data-scheme-choice]"));
      // A phone shows only the current choice (css/n.css): pressing it steps on to the next one.
      var folded = all.some(function (o) { return o !== b && getComputedStyle(o).display === "none"; });
      var choice = folded && b.getAttribute("aria-pressed") === "true" ? all[(all.indexOf(b) + 1) % all.length].getAttribute("data-scheme-choice") : b.getAttribute("data-scheme-choice");
      apply(choice);
      if (folded) { var now = group.querySelector('[aria-pressed="true"]'); if (now) now.focus(); }
    });
  }

  if (!button) return;
  function label() { button.setAttribute("aria-label", isDark() ? "Switch to light theme" : "Switch to dark theme"); }
  label();
  button.hidden = false;
  button.addEventListener("click", function () { apply(isDark() ? "light" : "dark"); label(); });
  document.addEventListener("themechange", label);
})();
