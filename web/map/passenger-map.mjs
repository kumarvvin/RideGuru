// SPDX-License-Identifier: AGPL-3.0-only
// #243 Houston street map for the passenger app: vendored MapLibre, vector tiles and label glyphs
// served by this same origin from the local OpenStreetMap dataset. No other host is ever contacted.
import * as module from "/vendor/maplibre-gl/maplibre-gl.mjs";
const lib = module.default?.Map ? module.default : module;

const C = { bg: "#0a0f17", water: "#0e2131", park: "#0f1f1a", airport: "#141b27", runway: "#1f2736",
  minor: "#1c2533", minorCase: "#0a0f17", primary: "#2c3a50", motorway: "#8a6a35", label: "#8796ad",
  halo: "#0a0f17", route: "#5eead4", routeCase: "#06201c" };
// Tiles go through one queue per page: at most TILE_PARALLEL requests at once, so the server's bounded
// connections stay free for ride requests. A tile the map stopped needing is dropped before it is sent;
// one already sent is allowed to finish (the server caches it). A refused connection is retried.
const TILE_PARALLEL = 4, TILE_PATH = /^rgtile:\/\/(\d{1,2})\/(\d{1,6})\/(\d{1,6})$/;
const tileQueue = []; let tilesActive = 0;
function pumpTiles() {
  while (tilesActive < TILE_PARALLEL && tileQueue.length) {
    const job = tileQueue.shift();
    if (job.signal.aborted) { job.reject(new DOMException("Tile no longer needed", "AbortError")); continue; }
    tilesActive++;
    job.run().finally(() => { tilesActive--; pumpTiles(); });
  }
}
lib.addProtocol("rgtile", (params, abort) => new Promise((resolve, reject) => {
  const m = TILE_PATH.exec(params.url);
  if (!m) { reject(new Error("Invalid tile address")); return; }
  const run = async () => {
    for (let attempt = 0; ; attempt++) {
      try {
        const r = await fetch(`${location.origin}/map/tiles/${m[1]}/${m[2]}/${m[3]}.mvt`, { credentials: "same-origin" });
        if (abort.signal.aborted) return reject(new DOMException("Tile no longer needed", "AbortError"));
        if (r.status === 204) return resolve({ data: new ArrayBuffer(0) });      // outside the dataset: nothing there
        if (!r.ok) return reject(new Error("Tile unavailable (" + r.status + ")"));
        return resolve({ data: await r.arrayBuffer() });
      } catch (err) {
        if (abort.signal.aborted || attempt >= 3) return reject(err);
        await new Promise(done => setTimeout(done, 300 * 2 ** attempt));
      }
    }
  };
  tileQueue.push({ run, reject, signal: abort.signal });
  pumpTiles();
}));
const width = (z9, z16) => ["interpolate", ["exponential", 1.6], ["zoom"], 8, z9 * .7, 9, z9, 16, z16];

function style(origin) {
  const road = (id, filter, color, w, extra = {}) => ({ id, type: "line", source: "osm", "source-layer": "roads", filter,
    layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": w, ...extra } });
  const cls = list => ["match", ["get", "class"], list, true, false];
  return {
    version: 8,
    glyphs: origin + "/map/fonts/{fontstack}/{range}.pbf",
    sources: { osm: { type: "vector", tiles: ["rgtile://{z}/{x}/{y}"], minzoom: 8, maxzoom: 16,
      attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a> (ODbL)' } },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": C.bg } },
      { id: "park", type: "fill", source: "osm", "source-layer": "park", paint: { "fill-color": C.park } },
      { id: "airport", type: "fill", source: "osm", "source-layer": "airport", paint: { "fill-color": C.airport } },
      { id: "water", type: "fill", source: "osm", "source-layer": "water", paint: { "fill-color": C.water } },
      { id: "waterway", type: "line", source: "osm", "source-layer": "waterway", paint: { "line-color": C.water, "line-width": width(.6, 3) } },
      { id: "runway", type: "line", source: "osm", "source-layer": "runway", paint: { "line-color": C.runway, "line-width": width(1, 18) } },
      road("minor", cls(["residential", "living_street", "unclassified", "service"]), C.minor, width(.3, 6)),
      road("secondary", cls(["secondary", "tertiary"]), C.primary, width(.6, 9), { "line-opacity": .85 }),
      road("primary", cls(["primary", "trunk"]), C.primary, width(.9, 12)),
      road("motorway", cls(["motorway"]), C.motorway, width(1.1, 13), { "line-opacity": .75 }),
      { id: "road-label", type: "symbol", source: "osm", "source-layer": "roads", minzoom: 13,
        filter: ["!=", ["get", "name"], ""],
        layout: { "symbol-placement": "line", "text-field": ["get", "name"], "text-font": ["Inter-Regular"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 13, 10, 16, 13], "text-max-angle": 30, "symbol-spacing": 320 },
        paint: { "text-color": C.label, "text-halo-color": C.halo, "text-halo-width": 1.4 } },
      { id: "place-label", type: "symbol", source: "osm", "source-layer": "labels",
        layout: { "text-field": ["get", "name"], "text-font": ["Inter-Medium"], "text-size": 12, "text-max-width": 9,
          "text-variable-anchor": ["top", "bottom", "left", "right"], "text-radial-offset": .6 },
        paint: { "text-color": ["match", ["get", "group"], "airport", "#c8d3e3", "hospital", "#f3a6b4", "#9fb0c6"],
          "text-halo-color": C.halo, "text-halo-width": 1.4 } },
    ],
  };
}

const lngLat = p => [p.lon, p.lat];

export function mountPassengerMap(container, { center, onPick, onDrag, onFail }) {
  let map, failed = false;
  const markers = {}, origin = location.origin;
  const fail = reason => { if (!failed) { failed = true; onFail?.(reason); } };
  const transformRequest = raw => {
    if (TILE_PATH.test(raw)) return { url: raw };          // same-origin tiles, fetched by the queue above
    const url = new URL(raw, location.href);
    if (url.origin !== origin) throw new Error("External map asset blocked");
    return { url: url.href };
  };
  try {
    map = new lib.Map({ container, style: style(origin), center: lngLat(center), zoom: 11, minZoom: 8, maxZoom: 18,
      maxBounds: [[-96.6, 28.9], [-94.3, 30.6]], attributionControl: false, dragRotate: false, pitchWithRotate: false,
      touchPitch: false, keyboard: true, transformRequest });
  } catch (err) { fail("WEBGL_UNAVAILABLE"); return null; }
  map.touchZoomRotate.disableRotation();
  map.addControl(new lib.AttributionControl({ compact: true,
    customAttribution: '<a href="/vendor/maplibre-gl/LICENSE.txt">MapLibre</a>' }), "bottom-right");
  map.addControl(new lib.NavigationControl({ showCompass: false }), "top-right");
  container.addEventListener("webglcontextlost", () => fail("WEBGL_LOST"), true);
  const ready = new Promise(resolve => map.on("load", () => {
    map.addSource("route", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    map.addLayer({ id: "route-case", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": C.routeCase, "line-width": width(5, 14) } });
    map.addLayer({ id: "route", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": C.route, "line-width": width(2.5, 8) } });
    map.addSource("areas", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    map.addLayer({ id: "area-halo", type: "circle", source: "areas",
      paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 14, 14, 34], "circle-color": "#f8d38a",
        "circle-opacity": .12, "circle-stroke-color": "#f8d38a", "circle-stroke-opacity": .45, "circle-stroke-width": 1 } });
    map.addLayer({ id: "area-count", type: "symbol", source: "areas",
      layout: { "text-field": ["get", "text"], "text-font": ["Inter-Medium"], "text-size": 12, "text-allow-overlap": true },
      paint: { "text-color": "#f8d38a", "text-halo-color": C.halo, "text-halo-width": 1.6 } });
    container.dataset.map = "ready";
    // "1" once every visible tile is drawn (screenshots and checks wait for it).
    map.on("dataloading", () => { container.dataset.idle = "0"; });
    map.on("idle", () => { container.dataset.idle = "1"; });
    resolve();
  }));
  map.on("error", e => { if (e?.error?.status === 503) fail("MAP_DATA_UNAVAILABLE"); });
  map.on("click", e => onPick?.({ lat: +e.lngLat.lat.toFixed(6), lon: +e.lngLat.lng.toFixed(6) }));

  const api = {
    ready,
    setPoint(kind, point, { draggable = false, label = "" } = {}) {
      if (!point) { markers[kind]?.remove(); delete markers[kind]; return; }
      let m = markers[kind];
      if (!m) {
        const el = document.createElement("div");
        el.className = "pin pin-" + kind;
        el.dataset.marker = kind;
        el.innerHTML = '<span class="pin-head"></span><span class="pin-stem"></span>';
        m = markers[kind] = new lib.Marker({ element: el, anchor: "bottom", draggable });
        m.on("dragend", () => { const p = m.getLngLat(); onDrag?.(kind, { lat: +p.lat.toFixed(6), lon: +p.lng.toFixed(6) }); });
        m.setLngLat(lngLat(point)).addTo(map);
      } else m.setLngLat(lngLat(point));
      m.setDraggable(draggable);
      m.getElement().setAttribute("aria-label", label || kind);
      m.getElement().title = label || kind;
    },
    async setRoute(geometry) {
      await ready;
      map.getSource("route").setData({ type: "FeatureCollection", features: geometry?.length > 1
        ? [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: geometry } }] : [] });
      container.dataset.routePoints = String(geometry?.length > 1 ? geometry.length : 0);   // for checks; no coordinates
    },
    async setAreas(areas) {
      await ready;
      map.getSource("areas").setData({ type: "FeatureCollection", features: (areas || []).map(a => ({ type: "Feature",
        properties: { text: a.count + (a.count === 1 ? " car" : " cars") }, geometry: { type: "Point", coordinates: [a.lon, a.lat] } })) });
    },
    fit(points, padding) {
      const pts = points.filter(Boolean);
      if (!pts.length) return;
      if (pts.length === 1) { map.easeTo({ center: pts[0], zoom: Math.max(map.getZoom(), 15), duration: 400 }); return; }
      const lons = pts.map(p => p[0]), lats = pts.map(p => p[1]);
      map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
        { padding: padding || 60, maxZoom: 16, duration: 500 });
    },
    center() { const c = map.getCenter(); return { lat: +c.lat.toFixed(6), lon: +c.lng.toFixed(6) }; },
    resize() { map.resize(); },
  };
  return api;
}
