/*
 * How a map looks: Standard or Minimal (the switch at the top right of every map; trip-map.js and journey.js call
 * window.mapStyle.attach(map, standardLayer)).
 * - Standard: OpenStreetMap's own tiles, as before (site.css turns them grey, or dark).
 * - Minimal: the same OpenStreetMap data, as vector tiles from OpenFreeMap, drawn by MapLibre in a quiet style with
 *   place names in English where OpenStreetMap has them: the way the Hub's own map apps draw theirs. Its colours follow
 *   the site: light or dark, or near-black with a hint of red in the New look.
 * MapLibre (1 MB) loads only when Minimal is first picked. Without WebGL the map stays Standard. The choice is kept as
 * "planner:map" in this browser; in the Hub, the Hub's kit keeps it with the person's account (data-keys in base.html).
 */
(function () {
  "use strict";

  var KEY = "planner:map";
  var OFM = "https://tiles.openfreemap.org";
  var ATTRIBUTION = '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> © <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">OpenMapTiles</a> © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>';
  var me = document.currentScript;
  var files = { lib: me.dataset.maplibre, plugin: me.dataset.plugin, css: me.dataset.css };
  var root = document.documentElement;
  var maps = [];

  // ---------- the minimal style ----------

  var THEMES = {
    light: { land: "#f1f1ef", water: "#d5dde4", green: "#e7eae3", building: "#e4e4e0", road: "#ffffff", roadMinor: "#fbfbfa", roadCase: "#dcdcda",
      border: "#b4b8bf", borderFaint: "#d2d4d8", label: "#6f747c", labelFaint: "#9aa0a8", labelWater: "#8aa0b3", halo: "#f1f1ef", country: "#4b5058" },
    dark: { land: "#1c1c1e", water: "#121316", green: "#1e211f", building: "#262628", road: "#2d2d30", roadMinor: "#252527", roadCase: "#1c1c1e",
      border: "#4a4a50", borderFaint: "#323236", label: "#8c8c93", labelFaint: "#66666d", labelWater: "#4e5560", halo: "#1c1c1e", country: "#a5a5ad" },
    noir: { land: "#16161b", water: "#060608", green: "#18191c", building: "#1e1e23", road: "#2a2a32", roadMinor: "#202026", roadCase: "#16161b",
      border: "#5a2e36", borderFaint: "#2e2024", label: "#8a8a94", labelFaint: "#5f5f69", labelWater: "#3d3d48", halo: "#101013", country: "#b9b9c2" },
    // The New look by day: warm paper, borders drawn in a faint red.
    paper: { land: "#f4f1ef", water: "#d8e0e6", green: "#e8ebe3", building: "#e8e3e1", road: "#ffffff", roadMinor: "#fbfaf9", roadCase: "#ddd6d4",
      border: "#d59ba4", borderFaint: "#e9d6d9", label: "#6b6e76", labelFaint: "#9a9ea6", labelWater: "#8399ab", halo: "#f4f1ef", country: "#573e46" }
  };
  var LINE = ["match", ["geometry-type"], ["LineString", "MultiLineString"], true, false];
  var POLY = ["match", ["geometry-type"], ["Polygon", "MultiPolygon"], true, false];
  var NAME = ["coalesce", ["get", "name:en"], ["get", "name_en"], ["get", "name:latin"], ["get", "name"]];
  var FONT = ["Noto Sans Regular"];

  function style(t) {
    return {
      version: 8,
      glyphs: OFM + "/fonts/{fontstack}/{range}.pbf",
      sources: { omt: { type: "vector", url: OFM + "/planet", attribution: ATTRIBUTION } },
      transition: { duration: 300, delay: 0 },
      layers: [
        { id: "land", type: "background", paint: { "background-color": t.land } },
        { id: "landcover", type: "fill", source: "omt", "source-layer": "landcover",
          filter: ["all", POLY, ["match", ["get", "class"], ["wood", "grass", "wetland"], true, false]],
          paint: { "fill-color": t.green, "fill-opacity": ["interpolate", ["linear"], ["zoom"], 6, 0.4, 12, 0.8] } },
        { id: "park", type: "fill", source: "omt", "source-layer": "park", filter: POLY, paint: { "fill-color": t.green, "fill-opacity": 0.5 } },
        { id: "water", type: "fill", source: "omt", "source-layer": "water", filter: ["all", POLY, ["!=", ["get", "brunnel"], "tunnel"]], paint: { "fill-color": t.water } },
        { id: "waterway", type: "line", source: "omt", "source-layer": "waterway", minzoom: 9, filter: LINE,
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-color": t.water, "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 9, 0.5, 14, 2, 18, 10] } },
        { id: "border-state", type: "line", source: "omt", "source-layer": "boundary", minzoom: 4,
          filter: ["all", ["==", ["get", "admin_level"], 4], ["!=", ["get", "maritime"], 1]],
          paint: { "line-color": t.borderFaint, "line-dasharray": [3, 2], "line-width": ["interpolate", ["linear"], ["zoom"], 4, 0.4, 10, 1] } },
        { id: "border-country", type: "line", source: "omt", "source-layer": "boundary",
          filter: ["all", ["==", ["get", "admin_level"], 2], ["!=", ["get", "maritime"], 1], ["!=", ["get", "disputed"], 1]],
          paint: { "line-color": t.border, "line-width": ["interpolate", ["linear"], ["zoom"], 2, 0.6, 8, 1.4] } },
        { id: "building", type: "fill", source: "omt", "source-layer": "building", minzoom: 14.5,
          paint: { "fill-color": t.building, "fill-opacity": ["interpolate", ["linear"], ["zoom"], 14.5, 0, 15.5, 1] } },
        { id: "road-minor", type: "line", source: "omt", "source-layer": "transportation", minzoom: 12.5,
          filter: ["all", LINE, ["match", ["get", "class"], ["minor", "service", "tertiary", "secondary"], true, false], ["!=", ["get", "brunnel"], "tunnel"]],
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-color": t.roadMinor, "line-opacity": ["interpolate", ["linear"], ["zoom"], 12.5, 0, 13.5, 1],
            "line-width": ["interpolate", ["exponential", 1.6], ["zoom"], 12.5, 0.5, 15, 2.5, 18, 12, 21, 60] } },
        { id: "road-major-case", type: "line", source: "omt", "source-layer": "transportation", minzoom: 11,
          filter: ["all", LINE, ["match", ["get", "class"], ["motorway", "trunk", "primary"], true, false], ["!=", ["get", "brunnel"], "tunnel"]],
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-color": t.roadCase, "line-opacity": ["interpolate", ["linear"], ["zoom"], 11, 0, 12.5, 1],
            "line-width": ["interpolate", ["exponential", 1.6], ["zoom"], 11, 1.8, 15, 6.5, 18, 20, 21, 90] } },
        { id: "road-major", type: "line", source: "omt", "source-layer": "transportation", minzoom: 6,
          filter: ["all", LINE, ["match", ["get", "class"], ["motorway", "trunk", "primary"], true, false], ["!=", ["get", "brunnel"], "tunnel"]],
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-color": t.road, "line-opacity": ["interpolate", ["linear"], ["zoom"], 6, 0.35, 11, 1],
            "line-width": ["interpolate", ["exponential", 1.6], ["zoom"], 6, 0.4, 11, 1, 15, 5, 18, 17, 21, 84] } },
        { id: "label-road", type: "symbol", source: "omt", "source-layer": "transportation_name", minzoom: 15,
          filter: ["all", LINE, ["match", ["get", "class"], ["motorway", "trunk", "primary", "secondary", "tertiary", "minor"], true, false]],
          layout: { "symbol-placement": "line", "text-field": NAME, "text-font": FONT, "text-size": 10.5, "symbol-spacing": 420 },
          paint: { "text-color": t.labelFaint, "text-halo-color": t.halo, "text-halo-width": 1.2 } },
        { id: "label-water", type: "symbol", source: "omt", "source-layer": "water_name", minzoom: 5,
          filter: ["match", ["geometry-type"], ["Point", "MultiPoint"], true, false],
          layout: { "text-field": NAME, "text-font": ["Noto Sans Italic"], "text-size": ["interpolate", ["linear"], ["zoom"], 5, 10, 14, 12.5], "text-letter-spacing": 0.08, "text-max-width": 6 },
          paint: { "text-color": t.labelWater, "text-halo-color": t.halo, "text-halo-width": 1 } },
        // Place names: only the main cities at a trip's scale, more as you zoom in, so the trip's own labels stand out.
        place("label-city-main", ["all", ["==", ["get", "class"], "city"], ["<=", ["coalesce", ["get", "rank"], 10], 3]], 4.5, 7, t),
        place("label-city", ["==", ["get", "class"], "city"], 7, null, t),
        place("label-town", ["==", ["get", "class"], "town"], 9, null, t),
        place("label-local", ["match", ["get", "class"], ["village", "suburb", "quarter", "neighbourhood"], true, false], 12, null, t),
        { id: "label-country", type: "symbol", source: "omt", "source-layer": "place", maxzoom: 7,
          filter: ["==", ["get", "class"], "country"],
          layout: { "text-field": ["upcase", NAME], "text-font": FONT, "text-size": ["interpolate", ["linear"], ["zoom"], 2, 10, 6, 13], "text-letter-spacing": 0.25, "text-max-width": 8 },
          paint: { "text-color": t.country, "text-opacity": 0.55, "text-halo-color": t.halo, "text-halo-width": 1.2 } }
      ]
    };
  }

  function place(id, filter, minzoom, maxzoom, t) {
    var layer = { id: id, type: "symbol", source: "omt", "source-layer": "place", minzoom: minzoom, filter: filter,
      layout: { "text-field": NAME, "text-font": FONT, "text-max-width": 7, "text-padding": 8, "text-letter-spacing": 0.06,
        "text-size": ["interpolate", ["linear"], ["zoom"], 5, ["match", ["get", "class"], "city", 11, 9.5], 12, ["match", ["get", "class"], "city", 14.5, "town", 12.5, 11], 16, ["match", ["get", "class"], "city", 16, 13]] },
      paint: { "text-color": t.label, "text-halo-color": t.halo, "text-halo-width": 1.4 } };
    if (maxzoom) layer.maxzoom = maxzoom;
    return layer;
  }

  function theme() {
    var dark = window.siteTheme ? window.siteTheme.isDark() : window.matchMedia("(prefers-color-scheme: dark)").matches;
    if (root.getAttribute("data-look") === "new") return dark ? THEMES.noir : THEMES.paper;
    return dark ? THEMES.dark : THEMES.light;
  }

  // ---------- loading MapLibre, once ----------

  var loading = null;
  function script(src) {
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }
  function load() {
    if (window.L && L.maplibreGL) return Promise.resolve();
    if (!loading) {
      var css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = files.css;
      document.head.appendChild(css);
      loading = script(files.lib).then(function () { return script(files.plugin); });
      loading.catch(function () { loading = null; });
    }
    return loading;
  }
  var canDraw = (function () {
    try {
      var c = document.createElement("canvas");
      return !!(window.WebGL2RenderingContext || window.WebGLRenderingContext) && !!(c.getContext("webgl2") || c.getContext("webgl"));
    } catch (e) { return false; }
  })();

  // ---------- the choice ----------

  function chosen() {
    try { return localStorage.getItem(KEY) === "minimal" ? "minimal" : "standard"; } catch (e) { return "standard"; }
  }
  function save(value) {
    try {
      if (value === "minimal") localStorage.setItem(KEY, "minimal");
      else localStorage.removeItem(KEY);
    } catch (e) { /* private browsing: for this page only */ }
  }
  var wanted = chosen();

  function show(state) {
    var map = state.map;
    state.buttons.forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-map-style") === wanted)); });
    var minimal = wanted === "minimal" && canDraw;
    map.getContainer().classList.toggle("map--minimal", minimal);
    if (!minimal) {
      if (!map.hasLayer(state.standard)) state.standard.addTo(map);
      if (state.gl) {
        map.removeLayer(state.gl);
        state.gl = null;
        if (map.attributionControl) map.attributionControl.removeAttribution(ATTRIBUTION);
      }
      return;
    }
    if (state.gl) return;
    map.getContainer().classList.add("map--loading");
    load().then(function () {
      if (wanted !== "minimal" || state.gl) return;
      var gl = state.gl = L.maplibreGL({ style: style(theme()), pane: "mapStyle", interactive: false });
      gl.addTo(map);   // a map still waiting for its first view adds it once it has one: hence whenReady
      map.whenReady(function () {
        var drawn = function () {
          map.getContainer().classList.remove("map--loading");
          if (state.gl === gl && map.hasLayer(state.standard)) map.removeLayer(state.standard);   // the Standard tiles stay until Minimal has drawn
        };
        var glMap = gl.getMaplibreMap();
        if (!glMap) return drawn();
        if (glMap.loaded()) drawn();
        else glMap.once("load", drawn);
      });
    }, function () {   // MapLibre could not be loaded: Standard it is
      map.getContainer().classList.remove("map--loading", "map--minimal");
      if (!map.hasLayer(state.standard)) state.standard.addTo(map);
    });
  }

  function attach(map, standard) {
    map.createPane("mapStyle").style.zIndex = 150;   // under Leaflet's own tiles (the railway overlay) and everything drawn on the map
    var state = { map: map, standard: standard, gl: null, buttons: [] };
    var Control = L.Control.extend({
      options: { position: map.getContainer().getAttribute("data-style-corner") || "topright" },   // a page may put it elsewhere
      onAdd: function () {
        var box = L.DomUtil.create("div", "leaflet-bar map-style");
        box.setAttribute("role", "group");
        box.setAttribute("aria-label", "Map style");
        [["standard", "Standard", "OpenStreetMap's own map"], ["minimal", "Minimal", canDraw ? "A quieter map from the same OpenStreetMap data" : "Needs WebGL, which this browser has switched off"]].forEach(function (o) {
          var b = L.DomUtil.create("button", "map-style__option", box);
          b.type = "button";
          b.setAttribute("data-map-style", o[0]);
          b.textContent = o[1];
          b.title = o[2];
          if (o[0] === "minimal" && !canDraw) b.disabled = true;
          state.buttons.push(b);
        });
        L.DomEvent.disableClickPropagation(box);
        L.DomEvent.on(box, "click", function (event) {
          var b = event.target.closest("[data-map-style]");
          if (!b || b.disabled) return;
          wanted = b.getAttribute("data-map-style");
          save(wanted);
          maps.forEach(show);
        });
        return box;
      }
    });
    var control = new Control().addTo(map);
    var box = control.getContainer();
    box.parentNode.insertBefore(box, box.parentNode.firstChild);   // first in its corner, above the zoom buttons
    maps.push(state);
    show(state);
    return state;
  }

  document.addEventListener("themechange", function () {   // light/dark, or the Original / New look
    maps.forEach(function (state) { if (state.gl && state.gl.getMaplibreMap()) state.gl.getMaplibreMap().setStyle(style(theme())); });
  });
  window.addEventListener("storage", function (event) {    // another tab, or the account's copy from another device
    if (event.key !== null && !/(^|:)planner:map$/.test(event.key)) return;
    var now = chosen();
    if (now !== wanted) { wanted = now; maps.forEach(show); }
  });

  // Room around what a map shows: pad on every side, and more where something floats over the map (the New look's
  // header, and its panels over a full-page map: [data-map-overlay]). A wide band at the top or foot pads that edge;
  // a panel on the left or right pads that side, as far as its far edge (the itinerary and its day panel side by side
  // pad the left as far as the day panel). Beside the map (the Original look, phones) nothing overlaps.
  function frame(map, pad) {
    var box = map.getContainer().getBoundingClientRect(), edge = { top: 0, right: 0, bottom: 0, left: 0 };
    document.querySelectorAll("[data-map-overlay]").forEach(function (panel) {
      if (panel.hidden || panel.closest("[hidden]")) return;
      var r = panel.getBoundingClientRect();
      var top = Math.max(r.top, box.top), bottom = Math.min(r.bottom, box.bottom), left = Math.max(r.left, box.left), right = Math.min(r.right, box.right);
      if (!r.width || bottom <= top || right <= left) return;   // not over the map
      if (right - left > box.width * 0.6 || bottom - top < box.height * 0.3) {   // a band across, or a short bar: it pads its edge
        if ((top + bottom) / 2 < box.top + box.height / 2) edge.top = Math.max(edge.top, bottom - box.top);
        else edge.bottom = Math.max(edge.bottom, box.bottom - top);
      } else if ((left + right) / 2 < box.left + box.width / 2) edge.left = Math.max(edge.left, right - box.left);   // the left side (panels side by side: the outer one's edge)
      else edge.right = Math.max(edge.right, box.right - left);
    });
    var room = function (n) { return Math.min(n, box.width * 0.7); };
    return { paddingTopLeft: [pad + room(edge.left), pad + edge.top], paddingBottomRight: [pad + room(edge.right), pad + edge.bottom] };
  }

  window.mapStyle = { attach: attach, frame: frame, current: function () { return wanted; } };
})();
