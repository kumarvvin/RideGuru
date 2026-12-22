// SPDX-License-Identifier: AGPL-3.0-only
// Home, Work and other places, saved on the rider's account (#92): private to the rider and the
// same on every device. Places from before, kept only on this device, move to the account only
// when the rider says so.
import { useEffect, useState } from "react";
import type { Api } from "./api/client";
import type { components } from "./api/schema";

export type SavedPoint = { lat: number; lon: number; label: string; id?: string; version?: number; name?: string; note?: string | null };
export type SavedKind = "home" | "work";
export type Saved = Partial<Record<SavedKind, SavedPoint>>;
type Place = components["schemas"]["SavedPlace"];

const memory: Record<string, Saved> = {};
const keyFor = (who: string) => "rg.mobile.places." + who;

// Older on-device places (before #92).
export function devicePlaces(who: string): Saved {
  try {
    const v = globalThis.localStorage?.getItem(keyFor(who));
    if (v) return JSON.parse(v) as Saved;
  } catch {
    /* fall back to memory */
  }
  return memory[who] ?? {};
}

export function forgetDevicePlaces(who: string) {
  memory[who] = {};
  try { globalThis.localStorage?.removeItem(keyFor(who)); } catch { /* memory only */ }
}

const asPoint = (p: Place): SavedPoint => ({ ...p.point, label: p.point.label ?? p.name, id: p.id, version: p.version, name: p.name, note: p.pickup_note });

export function useSavedPlaces(api: Api, who: string) {
  const [list, setList] = useState<Place[] | null>(null);
  const reload = async () => setList((await api.get<{ places: Place[] }>("/saved-places")).places);
  useEffect(() => { setList(null); reload().catch(() => setList([])); }, [who]);
  const saved: Saved = {};
  for (const p of list ?? []) if (p.kind !== "OTHER") saved[p.kind.toLowerCase() as SavedKind] = asPoint(p);
  const others = (list ?? []).filter((p) => p.kind === "OTHER").map(asPoint);
  const key = (what: string) => `place-${what}-${Date.now()}`;

  async function save(kind: SavedKind | "other", p: SavedPoint | null, name?: string) {
    const current = kind === "other" ? undefined : saved[kind];
    const point = p ? { lat: p.lat, lon: p.lon, label: p.label } : null;
    if (!p && current) await api.post("/saved-places/{id}/delete", { request_id: key("del") }, { id: current.id });
    else if (p && current) await api.post("/saved-places/{id}/update", { request_id: key("upd"), expected_version: current.version, point }, { id: current.id });
    else if (p) await api.post("/saved-places", { request_id: key("new"), kind: kind.toUpperCase(), name: name ?? (kind === "home" ? "Home" : kind === "work" ? "Work" : p.label.split(",")[0]), point });
    await reload();
  }
  async function rename(p: SavedPoint, name: string) {
    await api.post("/saved-places/{id}/update", { request_id: key("ren"), expected_version: p.version, name }, { id: p.id });
    await reload();
  }
  async function remove(p: SavedPoint) {
    await api.post("/saved-places/{id}/delete", { request_id: key("del") }, { id: p.id });
    await reload();
  }
  async function moveFromDevice() {
    const local = devicePlaces(who);
    for (const kind of ["home", "work"] as SavedKind[]) if (local[kind] && !saved[kind]) await save(kind, local[kind]!);
    forgetDevicePlaces(who);
    await reload();
  }
  return { loaded: list !== null, saved, others, save, rename, remove, moveFromDevice, hasDevicePlaces: Object.keys(devicePlaces(who)).length > 0 };
}
