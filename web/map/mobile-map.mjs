// SPDX-License-Identifier: AGPL-3.0-only
// Reuse the pinned MapLibre runtime and street fixture already served by #86.
import * as module from "/vendor/maplibre-gl/maplibre-gl.mjs";
const lib = module.default?.Map ? module.default : module;
const style = {
  version: 8,
  sources: { streets: { type: "geojson", data: "/map/streets.geojson" } },
  layers: [
    { id: "bg", type: "background", paint: { "background-color": "#0d1524" } },
    ...[["minor", "#1b2942", 1], ["major", "#283b5e", 2], ["highway", "#36507e", 3.5]].map(([kind, color, width]) =>
      ({ id: kind, type: "line", source: "streets", filter: ["==", ["get", "kind"], kind], paint: { "line-color": color, "line-width": width } })),
  ],
};
if (!document.querySelector('link[href="/vendor/maplibre-gl/maplibre-gl.css"]')) {
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = "/vendor/maplibre-gl/maplibre-gl.css";
  document.head.append(css);
}
const lngLat = p => [p[1], p[0]];
const loopback = url => ["127.0.0.1", "localhost"].includes(url.hostname) && ["http:", "https:"].includes(url.protocol);
window.rideGuruMountLocalMap = function (container, model, ready, failed) {
  let map, gone = false, loaded = false, markers = {}, current = model;
  const dispose = () => {
    if (gone) return;
    gone = true;
    clearTimeout(timer);
    container.removeEventListener("webglcontextlost", fail, true);
    try { map?.remove(); } catch { /* already gone */ }
    container.replaceChildren();
  };
  const fail = () => { if (!gone) { dispose(); failed(); } };
  const timer = setTimeout(fail, 10000);
  const marker = (key, point, label, color) => {
    if (!map) return;
    if (!point) { markers[key]?.remove(); delete markers[key]; return; }
    if (!markers[key]) {
      const el = document.createElement("div");
      el.dataset.rideguruMarker = key;
      el.title = label; el.setAttribute("aria-label", label);
      Object.assign(el.style, { background: color, color: "#0b1220", border: "2px solid #fff", borderRadius: "50%", width: "18px", height: "18px", boxShadow: "0 0 8px #0008" });
      markers[key] = new lib.Marker({ element: el }).setLngLat(lngLat(point)).addTo(map);
    } else markers[key].setLngLat(lngLat(point));
  };
  const update = data => {
    current = data;
    if (loaded && !gone) {
      marker("car", data.car, "Driver position", "#86efac");
      marker("person", data.person, "Passenger position", "#c4b5fd");
    }
  };
  fetch("/map/config.json", { credentials: "same-origin" }).then(r => {
    if (!r.ok) throw new Error("Map configuration unavailable");
    return r.json();
  }).then(cfg => {
    if (gone) return;
    let localOrigin;
    if (cfg.style_url) {
      const url = new URL(cfg.style_url);
      if (!loopback(url)) throw new Error("Local map only");
      localOrigin = url.origin;
    }
    const transformRequest = raw => {
      const url = new URL(raw, location.href);
      if (url.origin !== location.origin && url.origin !== localOrigin) throw new Error("External map asset blocked");
      return { url: url.href };
    };
    map = new lib.Map({ container, style: cfg.style_url || style, center: lngLat(model.from), zoom: 13,
      attributionControl: false, scrollZoom: false, dragRotate: false, pitchWithRotate: false, transformRequest });
    map.addControl(new lib.AttributionControl({ compact: false, customAttribution:
      (localOrigin ? "Local tile server" : "Synthetic test streets, not real streets") + ' · <a href="/vendor/maplibre-gl/LICENSE.txt">MapLibre</a>' }));
    container.addEventListener("webglcontextlost", fail, true);
    map.on("error", fail);
    map.on("load", () => {
      if (gone) return;
      try {
        marker("pickup", model.from, model.fromLabel || "Pickup", "#38bdf8");
        if (model.to) {
          marker("destination", model.to, model.toLabel || "Destination", "#a78bfa");
          const road = model.shape?.length >= 2;
          const points = road ? model.shape : [model.from, model.to];
          map.addSource("route", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: points.map(lngLat) } } });
          map.addLayer({ id: "route", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
            paint: { "line-color": "#38bdf8", "line-width": 4, ...(road ? {} : { "line-dasharray": [2, 2] }) } });
          const all = [model.from, model.to, ...points];
          map.fitBounds([[Math.min(...all.map(p => p[1])), Math.min(...all.map(p => p[0]))],
            [Math.max(...all.map(p => p[1])), Math.max(...all.map(p => p[0]))]], { padding: 36, maxZoom: 15, animate: false });
        }
        loaded = true;
        update(current);
        clearTimeout(timer);
        ready();
      } catch { fail(); }
    });
  }).catch(fail);
  return { update, dispose };
};
