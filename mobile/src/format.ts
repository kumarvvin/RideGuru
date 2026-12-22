// SPDX-License-Identifier: AGPL-3.0-only
import appData from "./data/app-data.json";
import { locale } from "./i18n";

export type Place = { id: string; area: string; label: string };

export const DATA = appData as unknown as {
  routes: Record<string, Record<string, [number, number]>>;
  capacity: Record<string, number[]>;
  places: Place[];
  cityRoutes: Record<string, Record<string, [number, number]>>;
  points: Record<string, [number, number]>;
  help: Record<string, unknown>;
};

export const AIRPORT_NAMES: Record<string, string> = { IAH: "Bush Intercontinental", HOU: "Hobby" };
export const VEHICLE_NAMES: Record<string, string> = {
  SEDAN: "Sedan", COMFORT: "Comfort", XL: "XL", SUV: "SUV", PREMIUM: "Premium",
};
export const STOP_NAMES: Record<string, string> = { FOOD: "Food", GROCERY: "Grocery", RESTROOM: "Restroom" };
export const WHEELCHAIR_VEHICLES = ["XL", "SUV"];

export const isAirport = (area: string) => area in AIRPORT_NAMES;
export const areas = () => Array.from(new Set(DATA.places.map((p) => p.area)));
export const cityAreas = () => Object.keys(DATA.cityRoutes).sort();
export const placesIn = (area: string) => DATA.places.filter((p) => p.area === area);

/** A short name for a place label: "IAH airport", or the part before the first comma. */
export function shortLabel(text: string) {
  const t = String(text || "").split(",")[0];
  const airport = t.match(/\((IAH|HOU)\)/);
  if (airport) return airport[1] + " airport";
  return t.length > 26 ? t.slice(0, 25) + "…" : t;
}

export function money(cents: number) {
  return "$" + (cents / 100).toFixed(2);
}

export function miles(m10: number) {
  return (m10 / 10).toFixed(m10 % 10 ? 1 : 0) + " mi";
}

export function count(n: number, word: string) {
  return n + " " + (n === 1 ? word : word + "s");
}

export function when(iso: string) {
  return new Date(iso).toLocaleString(locale(), { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function clock(iso: string) {
  return new Date(iso).toLocaleTimeString(locale(), { hour: "numeric", minute: "2-digit" });
}

export function niceName(label?: string | null) {
  if (!label) return "Your driver";
  if (label === "driver-unverified") return "New driver";
  const m = /^(driver|rider)-([a-z])$/.exec(label);
  if (m) return (m[1] === "driver" ? "Driver " : "Rider ") + m[2].toUpperCase();
  return label.length > 16 ? "Driver " + label.slice(-4).toUpperCase() : label;
}

type Leg = { direction: string; zone: string; airport?: string | null; destination_zone?: string };

export function ends(r: Leg): [string, string] {
  if (r.direction === "CITY") return [r.zone, r.destination_zone ?? ""];
  if (r.direction === "TO_AIRPORT") return [r.zone, r.airport ?? ""];
  return [r.airport ?? "", r.zone];
}

export function routeText(r: Leg) {
  const exact = r as Leg & { pickup_point?: { label: string } | null; dropoff_point?: { label: string } | null };
  if (exact.pickup_point && exact.dropoff_point) return shortLabel(exact.pickup_point.label) + " → " + shortLabel(exact.dropoff_point.label);
  const [from, to] = ends(r);
  return from + " → " + to;
}

/** Estimated miles×10 and minutes between two areas, or null if not served. */
export function estimate(from: string, to: string): [number, number] | null {
  if (isAirport(from) && !isAirport(to)) return DATA.routes[from]?.[to] ?? null;
  if (isAirport(to) && !isAirport(from)) return DATA.routes[to]?.[from] ?? null;
  if (!isAirport(from) && !isAirport(to) && from !== to) return DATA.cityRoutes[from]?.[to] ?? null;
  return null;
}

/** Most riders, for a vehicle, that still fit `bags` bags. */
export function maxSeats(vehicle: string) {
  return DATA.capacity[vehicle]?.length ?? 4;
}

export function maxBags(vehicle: string, seats: number) {
  return DATA.capacity[vehicle]?.[seats - 1] ?? 0;
}

export function friendly(code: string) {
  return code.replace(/_/g, " ").toLowerCase();
}

export const HELP_NAMES: Record<string, string> = {
  IDENTITY_MISMATCH: "Wrong person or car", UNSAFE_DRIVING: "Unsafe driving", HARASSMENT: "Harassment",
  EMERGENCY: "Emergency", OTHER: "Something else", BOOKING: "Booking", PAYMENT: "Payment",
  SERVICE: "Service", ACCESSIBILITY: "Accessibility", LOST_ITEM: "I lost an item", FOUND_ITEM: "I found an item",
  BAG: "Bag", ELECTRONICS: "Electronics", CLOTHING: "Clothing", TRAVEL_ESSENTIAL: "Travel document or essential",
  PUNCTUAL: "On time", CLEAN_VEHICLE: "Clean car", COURTEOUS: "Courteous", HELPFUL: "Helpful",
  SMOOTH_RIDE: "Smooth ride", READY_AT_PICKUP: "Ready at pickup", CLEAR_COMMUNICATION: "Clear communication",
};

export const FLIGHT_REASONS: Record<string, string> = {
  LATER_ARRIVAL: "Your flight is running late.",
  CHECKIN_TIME_RISK: "Your pickup may not leave enough time before your flight.",
  FLIGHT_CANCELLED: "Your flight was cancelled.",
  FLIGHT_DIVERTED: "Your flight was diverted.",
  FLIGHT_DEPARTED: "Your flight has already departed.",
  FLIGHT_UNKNOWN: "We can't confirm your flight's status.",
  CONFIRM_CURRENT_PLAN: "Please confirm your pickup time.",
};

export type HelpData = {
  safety: string[];
  support: { passenger: string[]; driver: string[] };
  items: string[];
  feedback: { passenger: string[]; driver: string[] };
};
export const HELP = DATA.help as unknown as HelpData;

export type Pricing = {
  driver_payout_cents: number; driver_fare_cents?: number; collection?: string; total_cents: number; operating_fee_cents?: number; insurance_cents?: number;
  external_fee_cents?: number; estimated_processing_cents?: number; tax_cents?: number;
  suggested_fare_cents?: number; driver_raise_cents?: number;
};

/** One line explaining an offer: what the driver keeps and each pass-through cost (PRICE-04). */
/** What the driver keeps of the rider's payment, in one line (as web/app.html keepsLine). */
export function keepsLine(p?: Pricing | null): string | null {
  if (!p) return null;
  if (p.collection === "DIRECT") return "Driver keeps 100% · direct pay, no app fee";
  const fare = p.driver_fare_cents ?? 0;
  if (p.collection === "IN_APP" && p.total_cents && fare) {
    const kept = p.driver_payout_cents ?? fare - ((p as { app_fee_cents?: number }).app_fee_cents ?? 0);
    return "Driver keeps " + Math.round((100 * kept) / fare) + "% of the fare · " + money(kept);
  }
  return "Driver keeps the whole fare · " + money(fare);
}

export function feeLine(p: Pricing) {
  const parts: string[] = [];
  if (p.operating_fee_cents) parts.push("platform " + money(p.operating_fee_cents));
  if (p.insurance_cents) parts.push("trip insurance " + money(p.insurance_cents));
  if (p.external_fee_cents) parts.push("airport " + money(p.external_fee_cents));
  if (p.estimated_processing_cents || !p.collection) parts.push("card " + money(p.estimated_processing_cents ?? 0));
  if (p.tax_cents) parts.push("tax " + money(p.tax_cents));
  const fees = (p.operating_fee_cents ?? 0) + (p.insurance_cents ?? 0) + (p.external_fee_cents ?? 0) +
    (p.estimated_processing_cents ?? 0) + (p.tax_cents ?? 0);
  let fare = (p.collection === "IN_APP" ? "Driver's fare " : "Driver keeps all ") + money(p.driver_fare_cents ?? p.driver_payout_cents);
  if (p.suggested_fare_cents !== undefined && p.driver_raise_cents !== undefined) {
    fare += p.driver_raise_cents > 0 ? ` (suggested ${money(p.suggested_fare_cents)} + ${money(p.driver_raise_cents)})`
      : p.driver_raise_cents < 0 ? ` (${money(-p.driver_raise_cents)} under the suggested fare)` : " (the suggested fare)";
  }
  return `${fare}. Costs at cost ${money(fees)}: ${parts.join(", ")}.`;
}
