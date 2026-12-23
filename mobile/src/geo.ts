// SPDX-License-Identifier: AGPL-3.0-only
import { STAGING } from "./staging";
// Map maths shared by the trip map and live location. Mirrors web/app.html.
import appData from "./data/app-data.json";

export type LatLon = [number, number];

export const POINTS = appData.points as unknown as Record<string, LatLon>;
export const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
export const APPROACH_MS = 4 * 60000; // simulated drive to pickup in test mode
const MPH = 28; // planning speed for rough arrival estimates
const ROAD_FACTOR = 1.3; // road miles per straight-line mile

export function mercator(p: LatLon, z: number): [number, number] {
  const size = 256 * 2 ** z;
  const lat = (p[0] * Math.PI) / 180;
  return [((p[1] + 180) / 360) * size, ((1 - Math.log(Math.tan(lat) + 1 / Math.cos(lat)) / Math.PI) / 2) * size];
}

/** A point a fraction f along the trip's modeled curve from a to b. */
export function routeAt(a: LatLon, b: LatLon, f: number): LatLon {
  const c: LatLon = [(a[0] + b[0]) / 2 + (b[1] - a[1]) * 0.16, (a[1] + b[1]) / 2 - (b[0] - a[0]) * 0.16];
  const u = 1 - f;
  return [u * u * a[0] + 2 * u * f * c[0] + f * f * b[0], u * u * a[1] + 2 * u * f * c[1] + f * f * b[1]];
}

export function milesBetween(p: LatLon, q: LatLon): number {
  const r = Math.PI / 180;
  const x = Math.sin(((q[0] - p[0]) * r) / 2) ** 2 + Math.cos(p[0] * r) * Math.cos(q[0] * r) * Math.sin(((q[1] - p[1]) * r) / 2) ** 2;
  return 3958.8 * 2 * Math.asin(Math.sqrt(x));
}

/** Where a simulated driver starts: about 2.5 miles from the pickup. */
export function approachStart(a: LatLon): LatLon {
  return [a[0] + 0.022, a[1] + 0.03];
}

/** Rough arrival estimate from a shared point to where the car is heading. */
export function estimateTo(point: LatLon, target: LatLon) {
  const miles = milesBetween(point, target) * ROAD_FACTOR;
  return { miles, minutes: Math.max(1, Math.round((miles / MPH) * 60)) };
}

// Street map tiles are off until the person turns them on: tile requests tell
// OpenStreetMap which part of the city a trip is in.
const MAP_PREF = "rg.mobile.map";
export type MapMode = "off" | "local" | "on";
let modeMemory: MapMode = "off";
export function mapMode(): MapMode {
  try {
    const value = globalThis.localStorage?.getItem(MAP_PREF);
    if (value === "local" || value === "on" || value === "off") return STAGING && value === "on" ? "local" : value;
  } catch { /* memory only */ }
  if (STAGING && modeMemory === "on") return "local";
  return modeMemory;
}
export function setMapMode(mode: MapMode) {
  modeMemory = mode;
  try { globalThis.localStorage?.setItem(MAP_PREF, mode); } catch { /* memory only */ }
}
export function streetMapOn(): boolean {
  const v = mapMode();
  return v === "on" && !(globalThis.navigator as { webdriver?: boolean } | undefined)?.webdriver;
}
export function setStreetMap(on: boolean) { setMapMode(on ? "on" : "off"); }
export function roadShape(value: unknown): LatLon[] | null {
  return Array.isArray(value) && value.length >= 2 && value.every(p =>
    Array.isArray(p) && p.length === 2 && p.every(Number.isFinite) &&
    Math.abs(p[0]) <= 85 && Math.abs(p[1]) <= 180) ? value as LatLon[] : null;
}
