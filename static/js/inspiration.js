/*
 * Inspiration (saved videos): play a video in its platform's own player only when Play is pressed (until then nothing
 * loads from the platform), paste a copied link, add a suggested tag, copy the Shortcut's address, add and remove notes
 * in place, say a slow form is working, and ask before removing. Without scripts, Play opens the video in its app and
 * the rest are plain forms.
 */
(function () {
  "use strict";

  // Play: the platform's player in place of the still. TikTok and YouTube may start playing at once.
  document.querySelectorAll("[data-play]").forEach(function (button) {
    button.addEventListener("click", function (event) {
      var player = button.closest("[data-player]");
      if (!player || !player.dataset.src) return;
      event.preventDefault();
      var src = player.dataset.src;
      if (/tiktok\.com\/player|youtube-nocookie\.com/.test(src)) src += (src.indexOf("?") < 0 ? "?" : "&") + "autoplay=1";
      var frame = document.createElement("iframe");
      frame.src = src;
      frame.title = player.dataset.title || "Video";
      frame.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture; clipboard-write; web-share";
      frame.allowFullscreen = true;
      frame.referrerPolicy = "strict-origin-when-cross-origin";
      player.replaceChildren(frame);
    });
  });

  // Paste: where the browser can read the clipboard (it asks first), one press fills the link in.
  document.querySelectorAll("[data-paste-button]").forEach(function (button) {
    if (!(navigator.clipboard && navigator.clipboard.readText)) return;
    button.hidden = false;
    button.addEventListener("click", function () {
      var input = button.form && button.form.querySelector('input[name="u"]');
      navigator.clipboard.readText().then(function (text) {
        if (input && text) {
          input.value = text.trim();
          input.focus();
        }
      }).catch(function () { if (input) input.focus(); });
    });
  });

  // A suggested tag, added to the tags typed so far.
  document.querySelectorAll("[data-tag]").forEach(function (button) {
    button.addEventListener("click", function () {
      var input = button.form && button.form.querySelector("[data-tags]");
      if (!input) return;
      var tags = input.value.split(",").map(function (t) { return t.trim(); }).filter(Boolean);
      if (tags.indexOf(button.dataset.tag) < 0) tags.push(button.dataset.tag);
      input.value = tags.join(", ");
      button.hidden = true;
    });
  });

  // Copy the Save page's address for the Shortcut.
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    var source = button.parentElement.querySelector("[data-copy-source]");
    if (!source || !(navigator.clipboard && navigator.clipboard.writeText)) { button.hidden = true; return; }
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(source.textContent.trim()).then(function () {
        button.textContent = "Copied";
        setTimeout(function () { button.textContent = "Copy"; }, 2000);
      });
    });
  });

  // Notes on what's in a video: added and removed without leaving the page, so a playing video keeps playing. The
  // planner sends back the notes redrawn; if that fails, the form is sent the plain way.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    var panel = form.closest && form.closest("[data-notes]");
    if (!panel || event.defaultPrevented || !window.fetch || !window.FormData) return;
    event.preventDefault();
    if (form.dataset.sending) return;
    form.dataset.sending = "1";
    var adding = form.classList.contains("n-vnotes__add");
    fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.text();
      })
      .then(function (text) {
        var holder = document.createElement("div");
        holder.innerHTML = text.trim();
        var fresh = holder.querySelector("[data-notes]");
        if (!fresh) throw new Error("no notes");
        panel.replaceWith(fresh);
        var input = fresh.querySelector('input[name="text"]');
        if (adding && input) input.focus({ preventScroll: true });
      })
      .catch(function () {
        delete form.dataset.sending;
        form.submit();
      });
  });

  // A form that takes a while (saving reads the platform; finding places asks Claude) says so, and isn't sent twice.
  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
        event.preventDefault();
        return;
      }
      var button = event.submitter || form.querySelector("[data-busy-text]");
      if (button && button.dataset.busyText) {
        if (form.dataset.sent) { event.preventDefault(); return; }
        form.dataset.sent = "1";
        button.setAttribute("aria-busy", "true");
        button.textContent = button.dataset.busyText;
      }
    });
  });
})();
