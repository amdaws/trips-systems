/*
 * Inspiration (saved videos): play a video in its platform's own player only when Play is pressed (until then nothing
 * loads from the platform, but for TikTok's paused preview on a video with no picture), paste a copied link, add a
 * suggested tag, copy the Shortcut's address, add and remove notes in place, make a chosen picture smaller, say a slow
 * form is working, and ask before removing. Without scripts, Play opens the video in its app and the rest are plain forms.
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

  // TikTok's preview (its player, paused on the cover, for a TikTok video with no picture): when the player says it
  // failed, it goes, and the card shows its plain face instead of TikTok's error.
  window.addEventListener("message", function (event) {
    if (event.origin !== "https://www.tiktok.com") return;
    var data = event.data;
    if (typeof data === "string") {
      try { data = JSON.parse(data); } catch (e) { return; }
    }
    if (!data || !data["x-tiktok-player"] || (data.type !== "onError" && data.type !== "onPlayerError")) return;
    document.querySelectorAll("iframe[data-cover]").forEach(function (frame) {
      if (frame.contentWindow === event.source) frame.remove();
    });
  });

  // A picture chosen for a video (a screenshot: TikTok shares none) is made smaller on the phone before it's sent, at
  // most 1200 pixels on its longer side as a JPEG; on a video's page, choosing it sends it.
  function shrink(input, done) {
    var file = input.files && input.files[0];
    if (!file || !/^image\/(jpeg|png|webp|heic|heif)$/.test(file.type) || !window.createImageBitmap || !window.DataTransfer) { done(); return; }
    createImageBitmap(file).then(function (bitmap) {
      var scale = Math.min(1, 1200 / Math.max(bitmap.width, bitmap.height));
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(function (blob) {
        if (blob && (blob.size < file.size || !/^image\/(jpeg|png)$/.test(file.type))) {
          var smaller = new DataTransfer();
          smaller.items.add(new File([blob], "picture.jpg", { type: "image/jpeg" }));
          input.files = smaller.files;
        }
        done();
      }, "image/jpeg", 0.85);
    }).catch(function () { done(); });
  }
  document.querySelectorAll("[data-picture]").forEach(function (input) {
    var sendNow = input.hasAttribute("data-picture-send");
    var form = input.form;
    var label = form && form.querySelector("[data-picture-label]");
    var button = form && form.querySelector("[data-picture-button]");
    if (sendNow && button) {
      input.classList.add("visually-hidden");
      button.hidden = true;
    }
    input.addEventListener("change", function () {
      if (!input.files || !input.files.length) return;
      if (sendNow && label) label.textContent = "Adding the picture…";
      shrink(input, function () {
        if (!sendNow) return;
        if (form.requestSubmit) form.requestSubmit(); else form.submit();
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
