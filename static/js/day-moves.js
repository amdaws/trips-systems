/*
 * Moving plans within a day, in the itinerary's day panel (templates/new/manage/_day_plan.html). Each activity, and the
 * hotel you arrive at, has a grip: pick it up (press and drag, with a mouse, a finger or a pen), the others make room as
 * it passes, and it settles where it is let go. With the keyboard: Space picks it up, the arrow keys move it, Space
 * drops it, Escape puts it back. Journeys have no grip: they keep their booked times.
 *
 * Dropped somewhere new, it is saved (manage_views.day_move, day_moves.py): it takes a time that fits there, and the
 * day's panel and its row in the itinerary are drawn again, the plans gliding to where they now are and the new time
 * glowing. A note at the panel's foot says what changed, with Undo. If the day had changed elsewhere meanwhile, it is
 * shown as it now is instead.
 */
(function () {
  "use strict";

  var panel = document.getElementById("day-panel");
  if (!panel || !window.plannerDays || !window.fetch) return;
  var status = panel.querySelector("[data-move-status]");
  var voice = panel.querySelector("[data-move-say]");
  var drag = null;   // a plan being dragged
  var held = null;   // a plan picked up with the keyboard
  var saving = false;
  var noteTimer = null;

  function reduced() {   // less motion asked for, here or in the Hub's Animations choice
    return document.documentElement.getAttribute("data-motion") === "off" || (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }
  function rows(list) { return Array.prototype.slice.call(list.children).filter(function (li) { return li.classList.contains("n-ev"); }); }
  function keys(list) { return rows(list).map(function (li) { return li.getAttribute("data-key"); }); }
  function titleOf(row) {
    var title = row.querySelector(".n-ev__title");
    return title ? title.textContent.replace(/^\s*(Check in|Arrive) · /, "").trim() : "it";
  }
  function after(ms, then) { return window.setTimeout(then, reduced() ? 0 : ms); }

  // ---- What happened, with Undo ----
  function note(text, undo, error) {
    window.clearTimeout(noteTimer);
    status.textContent = "";
    status.classList.toggle("is-error", !!error);
    var words = document.createElement("span");
    words.textContent = text;
    status.appendChild(words);
    if (undo) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn--small";
      button.textContent = "Undo";
      button.addEventListener("click", function () { hideNote(); undo(); });
      status.appendChild(button);
    }
    status.hidden = false;
    noteTimer = window.setTimeout(function () {
      if (!status.contains(document.activeElement)) hideNote();
    }, undo ? 8000 : 4500);
  }
  function hideNote() { window.clearTimeout(noteTimer); status.hidden = true; status.textContent = ""; }
  function say(text) { if (voice) voice.textContent = text; }   // for screen readers, while moving with the keyboard

  // ---- Gliding: from where things were to where they are now ----
  function positions(list) {
    var at = {};
    rows(list).forEach(function (li) { at[li.getAttribute("data-key")] = li.getBoundingClientRect().top; });
    return at;
  }
  function glide(list, before) {
    if (reduced()) return;
    rows(list).forEach(function (li) {
      var was = before[li.getAttribute("data-key")];
      if (was === undefined) return;
      var delta = was - li.getBoundingClientRect().top;
      if (Math.abs(delta) < 1) return;
      li.style.transition = "none";
      li.style.transform = "translate3d(0," + delta + "px,0)";
      li.getBoundingClientRect();   // (laid out there first)
      li.style.transition = "";
      li.style.transform = "";
    });
  }

  // ---- Saving a move, and drawing the day again ----
  function send(section, body) {
    return fetch(section.getAttribute("data-move-url"), {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": window.plannerDays.csrf(), "X-Requested-With": "fetch" },
      body: JSON.stringify(body)
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok && !data.stale) throw new Error("HTTP " + response.status);
        return data;
      });
    });
  }

  function redraw(section, data, landed, focusGrip) {
    var list = section.querySelector("[data-timeline]");
    var before = list ? positions(list) : {};
    var scroll = section.scrollTop;
    var holder = document.createElement("div");
    holder.innerHTML = data.plan;
    var fresh = holder.querySelector("[data-day-plan]");
    if (!fresh) return;
    fresh.hidden = section.hidden;
    section.parentNode.replaceChild(fresh, section);
    fresh.scrollTop = scroll;
    var freshList = fresh.querySelector("[data-timeline]");
    if (freshList) glide(freshList, before);
    var row = landed && fresh.querySelector('[data-key="' + landed + '"]');
    if (row) {
      row.classList.add("is-landed");
      window.setTimeout(function () { row.classList.remove("is-landed"); }, 1700);
      if (focusGrip) { var grip = row.querySelector("[data-grip]"); if (grip) grip.focus({ preventScroll: true }); }
    }
    if (data.row) {   // the day's row in the itinerary: its first activities, in their new order
      var day = fresh.getAttribute("data-day-plan");
      var old = document.getElementById("day-" + day);
      if (old) {
        holder.innerHTML = data.row;
        var newRow = holder.querySelector(".n-itin__day");
        if (newRow) {
          if (old.classList.contains("is-active")) newRow.classList.add("is-active");
          old.parentNode.replaceChild(newRow, old);
          window.plannerDays.markOpen();
        }
      }
    }
  }

  function commit(row, list, origin, byKeyboard) {
    var section = list.closest("[data-day-plan]");
    var key = row.getAttribute("data-key");
    var what = titleOf(row);
    var isStay = key.indexOf("stay:") === 0;
    saving = true;
    row.classList.add("is-saving");
    send(section, { moved: key, order: keys(list) }).then(function (data) {
      saving = false;
      if (data.stale) {
        redraw(section, data);
        note("This day had changed elsewhere, so it's shown as it is now. Try the move again.", null, true);
        return;
      }
      redraw(section, data, key, byKeyboard);
      var text = data.time ? (isStay ? "Arriving at " + what + " at " + data.time : "Moved " + what + " to " + data.time) : "Moved " + what;
      note(text, data.undo ? function () { undo(key, data.undo, what); } : null);
    }).catch(function () {
      saving = false;
      row.classList.remove("is-saving");
      var before = positions(list);
      list.insertBefore(row, origin);   // back where it was
      glide(list, before);
      note("Couldn't move " + what + ": check the connection and try again.", null, true);
    });
  }

  function undo(key, was, what) {
    var section = panel.querySelector('[data-day-plan="' + window.plannerDays.current() + '"]');
    if (!section || saving) return;
    saving = true;
    send(section, { moved: key, undo: was }).then(function (data) {
      saving = false;
      redraw(section, data, key);
      note(data.stale ? "This day had changed elsewhere, so it's shown as it is now." : "Put " + what + " back.", null, !!data.stale);
    }).catch(function () {
      saving = false;
      note("Couldn't put " + what + " back: check the connection and try again.", null, true);
    });
  }

  panel.addEventListener("click", function (event) {   // the hotel you arrive at, back to its check-in time
    var reset = event.target.closest("[data-reset-arrival]");
    if (!reset || saving) return;
    var section = reset.closest("[data-day-plan]");
    var key = reset.getAttribute("data-reset-arrival");
    var row = reset.closest(".n-ev");
    var what = row ? titleOf(row) : "the hotel";
    saving = true;
    send(section, { moved: key, undo: { arrival: null } }).then(function (data) {
      saving = false;
      redraw(section, data, key);
      note(what + ": back to its check-in time.");
    }).catch(function () {
      saving = false;
      note("Couldn't change it: check the connection and try again.", null, true);
    });
  });

  // ---- A day's own title (Aaron, 5 Dec 2026): the pencil beside it opens a box to type one; empty, or "Use the
  // location", puts back the city you sleep in (or the all-day activity). Saved, the day is drawn again. ----
  function saveTitle(section, url, title) {
    if (saving) return;
    saving = true;
    fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": window.plannerDays.csrf(), "X-Requested-With": "fetch" },
      body: JSON.stringify({ title: title })
    }).then(function (response) {
      if (!response.ok) throw new Error("HTTP " + response.status);
      return response.json();
    }).then(function (data) {
      saving = false;
      redraw(section, data);
      var fresh = panel.querySelector('[data-day-plan="' + section.getAttribute("data-day-plan") + '"] .n-dayp__title');
      if (fresh) fresh.focus({ preventScroll: true });
      note(data.title ? "Day title saved." : "The day's title is its location again.");
    }).catch(function () {
      saving = false;
      note("Couldn't save the title: check the connection and try again.", null, true);
    });
  }

  function openTitle(button) {
    var bar = button.closest("[data-title-bar]");
    var section = bar.closest("[data-day-plan]");
    var shown = bar.querySelector(".n-dayp__title").textContent.trim();
    var form = document.createElement("form");
    form.className = "n-dayp__titleform";
    var input = document.createElement("input");
    input.className = "input";
    input.type = "text";
    input.maxLength = 120;
    input.value = button.getAttribute("data-title-value") || shown;
    input.placeholder = "Empty: its location";
    input.setAttribute("aria-label", "The day's title (empty: its location)");
    var save = document.createElement("button");
    save.type = "submit";
    save.className = "btn btn--small btn--primary";
    save.textContent = "Save";
    var cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "btn btn--small";
    cancel.textContent = "Cancel";
    form.appendChild(input);
    form.appendChild(save);
    form.appendChild(cancel);
    var close = function () { form.remove(); bar.hidden = false; button.focus({ preventScroll: true }); };
    form.addEventListener("submit", function (event) { event.preventDefault(); saveTitle(section, button.getAttribute("data-title-url"), input.value); });
    cancel.addEventListener("click", close);
    input.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); }
    });
    bar.hidden = true;
    bar.parentNode.insertBefore(form, bar.nextSibling);
    input.focus();
    input.select();
  }

  panel.addEventListener("click", function (event) {
    var edit = event.target.closest("[data-title-edit]");
    if (edit) { openTitle(edit); return; }
    var clear = event.target.closest("[data-title-clear]");
    if (clear) saveTitle(clear.closest("[data-day-plan]"), clear.getAttribute("data-title-url"), "");
  });

  // ---- Dragging ----
  function pickUp(grip, y) {
    var row = grip.closest(".n-ev");
    var list = row.parentNode;
    var items = rows(list);
    var scroller = row.closest(".n-dayp__day");
    var gap = parseFloat(window.getComputedStyle(list).rowGap) || 0;
    var spots = items.map(function (li) {
      var r = li.getBoundingClientRect();
      return { top: r.top + scroller.scrollTop, height: r.height };
    });
    var from = items.indexOf(row);
    hideNote();
    drag = {
      grip: grip, row: row, list: list, items: items, spots: spots, from: from, to: from, gap: gap,
      scroller: scroller, startY: y, lastY: y, startScroll: scroller.scrollTop, origin: row.nextSibling, frame: 0
    };
    list.classList.add("is-sorting");
    row.classList.add("is-lifted", "is-dragging");
    row.style.transform = "translate3d(0,0,0) scale(1.02)";
    drag.frame = window.requestAnimationFrame(edgeScroll);
  }

  function follow(y) {
    var d = drag;
    d.lastY = y;
    var me = d.spots[d.from];
    var first = d.spots[0], last = d.spots[d.spots.length - 1];
    var dy = y - d.startY + (d.scroller.scrollTop - d.startScroll);
    dy = Math.max(first.top - me.top, Math.min(dy, last.top + last.height - me.top - me.height));
    d.row.style.transform = "translate3d(0," + dy + "px,0) scale(1.02)";
    var centre = me.top + me.height / 2 + dy;
    var to = d.from;
    for (var i = d.from + 1; i < d.spots.length; i++) if (centre > d.spots[i].top + d.spots[i].height / 2) to = i;
    for (var j = d.from - 1; j >= 0; j--) if (centre < d.spots[j].top + d.spots[j].height / 2) to = j;
    d.to = to;
    var step = me.height + d.gap;
    d.items.forEach(function (li, k) {
      if (k === d.from) return;
      var shift = d.from < k && k <= to ? -step : to <= k && k < d.from ? step : 0;
      li.style.transform = shift ? "translate3d(0," + shift + "px,0)" : "";
    });
  }

  function edgeScroll() {   // near the panel's top or foot, it scrolls
    if (!drag) return;
    var box = drag.scroller.getBoundingClientRect(), edge = 56, speed = 0;
    if (drag.lastY < box.top + edge) speed = -Math.ceil((box.top + edge - drag.lastY) / 6);
    else if (drag.lastY > box.bottom - edge) speed = Math.ceil((drag.lastY - box.bottom + edge) / 6);
    if (speed) { drag.scroller.scrollTop += speed; follow(drag.lastY); }
    drag.frame = window.requestAnimationFrame(edgeScroll);
  }

  function letGo(cancelled) {
    var d = drag;
    drag = null;
    window.cancelAnimationFrame(d.frame);
    var to = cancelled ? d.from : d.to;
    var offset = 0;
    if (to > d.from) for (var i = d.from + 1; i <= to; i++) offset += d.spots[i].height + d.gap;
    if (to < d.from) for (var j = to; j < d.from; j++) offset -= d.spots[j].height + d.gap;
    d.row.classList.remove("is-dragging");
    d.row.classList.add("is-settling");
    d.row.style.transform = "translate3d(0," + offset + "px,0)";
    if (cancelled) d.items.forEach(function (li, k) { if (k !== d.from) li.style.transform = ""; });
    after(230, function () {   // settled: now really there
      d.items.forEach(function (li) { li.style.transition = "none"; li.style.transform = ""; });
      if (to !== d.from) d.list.insertBefore(d.row, to > d.from ? d.items[to].nextSibling : d.items[to]);
      d.list.getBoundingClientRect();
      d.items.forEach(function (li) { li.style.transition = ""; });
      d.row.classList.remove("is-lifted", "is-settling");
      d.list.classList.remove("is-sorting");
      if (to !== d.from) commit(d.row, d.list, d.origin, false);
    });
  }

  panel.addEventListener("pointerdown", function (event) {
    var grip = event.target.closest("[data-grip]");
    if (!grip || drag || held || saving || (event.pointerType === "mouse" && event.button !== 0)) return;
    event.preventDefault();
    try { grip.setPointerCapture(event.pointerId); } catch (e) { /* still follows the moves below */ }
    pickUp(grip, event.clientY);
  });
  panel.addEventListener("pointermove", function (event) { if (drag) { event.preventDefault(); follow(event.clientY); } });
  panel.addEventListener("pointerup", function () { if (drag) letGo(false); });
  panel.addEventListener("pointercancel", function () { if (drag) letGo(true); });
  panel.addEventListener("lostpointercapture", function () { if (drag) letGo(false); });

  // ---- With the keyboard ----
  function hold(grip) {
    var row = grip.closest(".n-ev");
    held = { grip: grip, row: row, list: row.parentNode, origin: row.nextSibling, start: rows(row.parentNode).indexOf(row) };
    hideNote();
    row.classList.add("is-lifted");
    say("Picked up " + titleOf(row) + ". Use the up and down arrows to move it, Space to drop it, Escape to put it back.");
  }

  function shift(by) {
    var list = held.list, items = rows(list), at = items.indexOf(held.row), to = at + by;
    if (to < 0 || to >= items.length) return;
    var before = positions(list);
    list.insertBefore(held.row, by > 0 ? items[to].nextSibling : items[to]);
    glide(list, before);
    held.grip.focus({ preventScroll: true });
    held.row.scrollIntoView({ block: "nearest" });
    var next = rows(list)[to + (by > 0 ? -1 : 1)];
    say((by > 0 ? "After " : "Before ") + (next ? titleOf(next) : "the rest") + ".");
  }

  function release(cancelled) {
    var h = held;
    held = null;
    h.row.classList.remove("is-lifted");
    var moved = rows(h.list).indexOf(h.row) !== h.start;
    if (cancelled && moved) {
      var before = positions(h.list);
      h.list.insertBefore(h.row, h.origin);
      glide(h.list, before);
      h.grip.focus({ preventScroll: true });
      say("Put back.");
    } else if (moved) {
      commit(h.row, h.list, h.origin, true);
    } else {
      say("Dropped where it was.");
    }
  }

  panel.addEventListener("keydown", function (event) {
    var grip = event.target.closest && event.target.closest("[data-grip]");
    if (!grip || drag || saving) return;
    if (!held) {
      if (event.key === " " || event.key === "Enter") { event.preventDefault(); hold(grip); }
      return;
    }
    if (event.key === "ArrowUp" || event.key === "ArrowDown") { event.preventDefault(); shift(event.key === "ArrowDown" ? 1 : -1); }
    else if (event.key === " " || event.key === "Enter") { event.preventDefault(); release(false); }
    else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); release(true); }
    else if (event.key === "Tab") release(false);
  });
  panel.addEventListener("focusout", function (event) {   // left with something still held: it stays where it is now
    if (held && event.target === held.grip && !held.row.contains(event.relatedTarget)) {
      window.setTimeout(function () { if (held && document.activeElement !== held.grip) release(false); }, 0);
    }
  });
})();
