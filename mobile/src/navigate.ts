// SPDX-License-Identifier: AGPL-3.0-only
// "Navigate with": drivers navigate in the app they already use; RideGuru only hands
// over the destination (the pickup until the trip starts, then the drop-off).
// The choice is remembered per driver on this device. Mirrors navUrl() and
// mapsLinks() in web/app.html. No React Native imports, so plain node can test it.

export type NavApp = "google" | "apple" | "waze" | "organic" | "osmand";
export type Dest = { lat?: number; lon?: number; label: string };
type Point = { lat: number; lon: number; label?: string } | null;
type Leg = { status: string; direction: string; zone: string; airport?: string | null; destination_zone?: string;
  pickup_point?: Point; dropoff_point?: Point };

export const NAV_APPS: { id: NavApp; name: string; android?: boolean }[] = [
  { id: "google", name: "Google Maps" },
  { id: "apple", name: "Apple Maps" },
  { id: "waze", name: "Waze" },
  { id: "organic", name: "Organic Maps", android: true },
  { id: "osmand", name: "OsmAnd", android: true },
];

/** "android", "ios" or "other": React Native's Platform.OS, or the browser's user agent on web. */
export function deviceKind(os: string, userAgent = ""): "android" | "ios" | "other" {
  if (os === "android" || /Android/i.test(userAgent)) return "android";
  if (os === "ios" || /iPhone|iPad|iPod/i.test(userAgent)) return "ios";
  return "other";
}

export function navApps(device: string) {
  return NAV_APPS.filter((a) => !a.android || device === "android");
}

// Saved on the device (localStorage on web; memory only in the native app for now).
const memory = new Map<string, string>();
const key = (driver: string) => "rg.nav." + driver;

export function savedNav(driver: string, device: string): NavApp {
  let saved: string | null | undefined = memory.get(key(driver));
  try { saved = globalThis.localStorage?.getItem(key(driver)) ?? saved; } catch { /* memory only */ }
  const apps = navApps(device);
  return (apps.find((a) => a.id === saved) ?? apps.find((a) => a.id === (device === "ios" ? "apple" : "google"))!).id;
}

export function saveNav(driver: string, app: NavApp) {
  memory.set(key(driver), app);
  try { globalThis.localStorage?.setItem(key(driver), app); } catch { /* memory only */ }
}

/** Where to navigate now: the exact point when the ride has them, else the area name. */
export function navDest(r: Leg): Dest {
  const toPickup = r.status !== "IN_PROGRESS";
  const point = toPickup ? r.pickup_point : r.dropoff_point;
  if (point && r.pickup_point && r.dropoff_point) return { lat: point.lat, lon: point.lon, label: point.label ?? "" };
  const area = toPickup
    ? (r.direction === "FROM_AIRPORT" ? r.airport : r.zone)
    : (r.direction === "CITY" ? r.destination_zone : r.direction === "TO_AIRPORT" ? r.airport : r.zone);
  const name = area ?? "";
  return { label: name === "IAH" || name === "HOU" ? name + " airport Houston" : name + ", TX" };
}

export function navUrl(app: NavApp, dest: Dest): string {
  const exact = dest.lat !== undefined && dest.lon !== undefined;
  const ll = exact ? dest.lat + "," + dest.lon : "";
  const q = encodeURIComponent(exact ? ll : dest.label);
  const name = encodeURIComponent(dest.label || "Pickup");
  if (app === "apple") return "https://maps.apple.com/?daddr=" + q + "&dirflg=d";
  if (app === "waze") return "https://waze.com/ul?" + (exact ? "ll=" : "q=") + q + "&navigate=yes";
  // The Android apps need a point; an area name opens the phone's map chooser instead.
  if (app === "organic") return exact ? "om://route?dll=" + ll + "&daddr=" + name + "&type=vehicle" : "geo:0,0?q=" + q;
  if (app === "osmand") return exact ? "osmand.api://navigate?dest_lat=" + dest.lat + "&dest_lon=" + dest.lon + "&dest_name=" + name + "&profile=car" : "geo:0,0?q=" + q;
  return "https://www.google.com/maps/dir/?api=1&travelmode=driving&destination=" + q;
}
