// SPDX-License-Identifier: AGPL-3.0-only
// Opt-in same-origin MapLibre for the exported phone app; native Expo keeps its map.
import React, { useEffect, useRef, useState } from "react";
import { Platform } from "react-native";
import type { LatLon } from "../geo";

type MapModel = { from: LatLon; to?: LatLon; shape?: LatLon[] | null; car?: LatLon | null; person?: LatLon | null; fromLabel?: string; toLabel?: string };
type Mount = (node: HTMLElement, model: MapModel, ready: () => void, failed: () => void) => { update: (data: MapModel) => void; dispose: () => void };
type MapWindow = Window & { rideGuruMountLocalMap?: Mount };
let loading: Promise<Mount> | undefined;
function load(): Promise<Mount> {
  const w = window as MapWindow;
  if (w.rideGuruMountLocalMap) return Promise.resolve(w.rideGuruMountLocalMap);
  if (!loading) {
    loading = new Promise<Mount>((resolve, reject) => {
      const script = document.createElement("script");
      script.type = "module";
      script.src = "/map/mobile-map.mjs";
      script.onload = () => w.rideGuruMountLocalMap ? resolve(w.rideGuruMountLocalMap) : reject(new Error("Map module unavailable"));
      script.onerror = () => reject(new Error("Map module unavailable"));
      document.head.appendChild(script);
    }).catch((error: unknown) => { loading = undefined; throw error; });
  }
  return loading;
}

export function LocalStreetMap({ enabled, model }: { enabled: boolean; model: MapModel }) {
  const target = useRef<HTMLDivElement | null>(null);
  const current = useRef(model);
  current.current = model;
  const instance = useRef<ReturnType<Mount> | null>(null);
  const [ready, setReady] = useState(false);
  const routeKey = JSON.stringify([model.from, model.to, model.shape, model.fromLabel, model.toLabel]);
  useEffect(() => {
    setReady(false);
    if (!enabled || Platform.OS !== "web" || !target.current) return;
    let active = true;
    const node = target.current;
    load().then(mount => {
      if (!active) return;
      instance.current = mount(node, current.current, () => { if (active) setReady(true); }, () => { if (active) setReady(false); });
    }).catch(() => { if (active) setReady(false); });
    return () => {
      active = false;
      instance.current?.dispose();
      instance.current = null;
    };
  }, [enabled, routeKey]);
  const carKey = JSON.stringify([model.car, model.person]);
  useEffect(() => { instance.current?.update(current.current); }, [carKey]);
  if (Platform.OS !== "web" || !enabled) return null;
  return React.createElement("div", {
    ref: target, "data-testid": "local-street-map", "data-map-ready": ready ? "1" : "0",
    "aria-hidden": !ready,
    style: { position: "absolute", inset: 0, visibility: ready ? "visible" : "hidden", overflow: "hidden" },
  });
}
