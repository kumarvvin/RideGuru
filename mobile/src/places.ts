// SPDX-License-Identifier: AGPL-3.0-only
// Home and Work: kept only on this device, per account. Nothing is sent until the rider books a ride to one.
export type SavedPoint = { lat: number; lon: number; label: string };
export type SavedKind = "home" | "work";
export type Saved = Partial<Record<SavedKind, SavedPoint>>;

const memory: Record<string, Saved> = {};
const keyFor = (who: string) => "rg.mobile.places." + who;

export function savedPlaces(who: string): Saved {
  try {
    const v = globalThis.localStorage?.getItem(keyFor(who));
    if (v) return JSON.parse(v) as Saved;
  } catch {
    /* fall back to memory */
  }
  return memory[who] ?? {};
}

export function savePlace(who: string, kind: SavedKind, p: SavedPoint | null): Saved {
  const all = { ...savedPlaces(who) };
  if (p) all[kind] = { lat: p.lat, lon: p.lon, label: p.label };
  else delete all[kind];
  memory[who] = all;
  try {
    globalThis.localStorage?.setItem(keyFor(who), JSON.stringify(all));
  } catch {
    /* memory only */
  }
  return all;
}
