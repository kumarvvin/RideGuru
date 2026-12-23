// SPDX-License-Identifier: AGPL-3.0-only
// Trip map and live location (signed-in mode). Drivers can share a live position
// while the app is open; riders see the car and a rough arrival estimate, and can
// share one pickup point. Test mode uses a simulator that follows the trip.
import React, { useEffect, useState } from "react";
import { AppState, Image, View, type LayoutChangeEvent } from "react-native";
import type { Api, Ride } from "../api/client";
import type { components } from "../api/schema";
import { useApp, useLoad } from "../app-context";
import { ends, isAirport, shortLabel } from "../format";
import { APPROACH_MS, POINTS, TILE_URL, approachStart, estimateTo, mercator, milesBetween, routeAt, streetMapOn, mapMode, roadShape, type LatLon } from "../geo";
import { Banner, Button, C, Muted, Row, Text } from "../ui";
import { HelpButton } from "./Help";
import { LocalStreetMap } from "./LocalStreetMap";

type LocationView = components["schemas"]["LocationView"];
type Marks = { car?: LatLon | null; person?: LatLon | null; carTo?: LatLon | null; shape?: LatLon[] | null };

const H = 190;

/** A place on the map: an area name ("Katy", "IAH") or an exact point. */
export type MapEnd = string | { lat: number; lon: number; label: string; area?: string | null };

/** The trip on a map: OpenStreetMap streets when turned on, otherwise a plain background. */
/** The route's colour along its length: cyan at the pickup to violet at the drop-off. */
function glowAt(t: number): string {
  const a = [0x38, 0xbd, 0xf8], b = [0xa7, 0x8b, 0xfa];
  return "#" + a.map((v, i) => Math.round(v + (b[i] - v) * t).toString(16).padStart(2, "0")).join("");
}

/** Points every `gap` pixels along a drawn polyline. */
function dotsAlong(line: [number, number][], gap: number): [number, number][] {
  const out: [number, number][] = [line[0]];
  for (let i = 1; i < line.length; i++) {
    const [p, q] = [line[i - 1], line[i]];
    const k = Math.max(1, Math.round(Math.hypot(q[0] - p[0], q[1] - p[1]) / gap));
    for (let j = 1; j <= k; j++) out.push([p[0] + ((q[0] - p[0]) * j) / k, p[1] + ((q[1] - p[1]) * j) / k]);
  }
  return out;
}

export function TripMap({ from: fromEnd, to: toEnd, marks = {} }: { from: MapEnd; to: MapEnd; marks?: Marks }) {
  const [W, setW] = useState(340);
  const onLayout = (e: LayoutChangeEvent) => setW(Math.round(e.nativeEvent.layout.width) || 340);
  const pointOf = (e: MapEnd): LatLon | undefined => typeof e === "string" ? POINTS[e] : [e.lat, e.lon];
  const nameOf = (e: MapEnd) => typeof e === "string" ? e : shortLabel(e.label);
  const areaOf = (e: MapEnd) => typeof e === "string" ? e : e.area || "";
  const exact = typeof fromEnd !== "string";
  const A = pointOf(fromEnd), B = pointOf(toEnd);
  const from = nameOf(fromEnd), to = nameOf(toEnd);
  if (!A || !B) return null;
  const pad = 30;
  const shape = roadShape(marks.shape);
  const pts = [A, B, marks.car, marks.person, ...(shape ?? [])].filter(Boolean) as LatLon[];
  let z = exact ? 15 : 13;
  let box = [0, 0, 0, 0];
  for (; z > 7; z--) {
    const xy = pts.map((p) => mercator(p, z));
    box = [Math.min(...xy.map((p) => p[0])), Math.min(...xy.map((p) => p[1])), Math.max(...xy.map((p) => p[0])), Math.max(...xy.map((p) => p[1]))];
    if (box[2] - box[0] <= W - 2 * pad && box[3] - box[1] <= H - 2 * pad) break;
  }
  const cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2;
  const xy = (p: LatLon): [number, number] => { const m = mercator(p, z); return [m[0] - cx + W / 2, m[1] - cy + H / 2]; };
  const tiles: { key: string; uri: string; left: number; top: number }[] = [];
  const street = streetMapOn();
  if (street) {
    const n = 2 ** z;
    for (let tx = Math.floor((cx - W / 2) / 256); tx <= Math.floor((cx + W / 2) / 256); tx++) {
      for (let ty = Math.floor((cy - H / 2) / 256); ty <= Math.floor((cy + H / 2) / 256); ty++) {
        if (tx < 0 || ty < 0 || tx >= n || ty >= n) continue;
        tiles.push({ key: `${z}/${tx}/${ty}`, uri: TILE_URL.replace("{z}", String(z)).replace("{x}", String(tx)).replace("{y}", String(ty)),
          left: tx * 256 - cx + W / 2, top: ty * 256 - cy + H / 2 });
      }
    }
  }
  // The route as closely spaced dots, so no drawing library is needed.
  const a = xy(A), b = xy(B);
  const length = Math.hypot(b[0] - a[0], b[1] - a[1]) * 1.15;
  const steps = Math.max(12, Math.round(length / 4));
  // The road route when the server has one, else a gentle curve between the ends.
  const dots = shape ? dotsAlong(shape.map(xy), 4) : Array.from({ length: steps + 1 }, (_, i) => xy(routeAt(A, B, i / steps)));
  const approach: [number, number][] = [];
  if (marks.car && marks.carTo) {
    const p = xy(marks.car), q = xy(marks.carTo);
    const k = Math.max(2, Math.round(Math.hypot(q[0] - p[0], q[1] - p[1]) / 9));
    for (let i = 0; i <= k; i++) approach.push([p[0] + ((q[0] - p[0]) * i) / k, p[1] + ((q[1] - p[1]) * i) / k]);
  }
  const dot = (p: [number, number], size: number, color: string, key: string) => (
    <View key={key} style={{ position: "absolute", left: p[0] - size / 2, top: p[1] - size / 2, width: size, height: size, borderRadius: size / 2, backgroundColor: color }} />
  );
  const end = (p: [number, number], area: string, start: boolean) => isAirport(area)
    ? <View style={{ position: "absolute", left: p[0] - 9, top: p[1] - 9, width: 18, height: 18, borderRadius: 4, backgroundColor: C.accent, borderWidth: 2.5, borderColor: C.bg }} />
    : <View style={{ position: "absolute", left: p[0] - 9, top: p[1] - 9, width: 18, height: 18, borderRadius: 9, backgroundColor: start ? C.bg : C.glowB, borderWidth: 3, borderColor: start ? C.glowA : "#ede9fe" }} />;
  const label = (p: [number, number], text: string) => (
    <Text style={{ position: "absolute", left: Math.min(Math.max(p[0], 44), W - 44) - 60, width: 120, top: p[1] > H - 34 ? p[1] - 28 : p[1] + 12,
      textAlign: "center", fontSize: 12, fontWeight: "700", color: C.ink, textShadowColor: C.bg, textShadowRadius: 4 }}>{text}</Text>
  );
  const car = marks.car ? xy(marks.car) : null;
  const person = marks.person ? xy(marks.person) : null;
  return (
    <View onLayout={onLayout} accessibilityRole="image" accessibilityLabel={`Map from ${from} to ${to}`}
      style={{ height: H, borderRadius: 12, overflow: "hidden", backgroundColor: "#0b1220" }}>
      {tiles.map((t) => <Image key={t.key} source={{ uri: t.uri }} style={{ position: "absolute", left: t.left, top: t.top, width: 256, height: 256, opacity: 0.55 }} />)}
      {dots.map((p, i) => dot(p, 12, glowAt(i / Math.max(1, dots.length - 1)) + "33", "w" + i))}
      {dots.map((p, i) => dot(p, 5, glowAt(i / Math.max(1, dots.length - 1)), "r" + i))}
      {approach.map((p, i) => dot(p, 4, "#86efac", "a" + i))}
      {end(a, areaOf(fromEnd), true)}
      {end(b, areaOf(toEnd), false)}
      {label(a, from)}
      {label(b, to)}
      {person ? dot(person, 12, "#c4b5fd", "person") : null}
      {car ? <View testID="map-car" style={{ position: "absolute", left: car[0] - 9, top: car[1] - 9, width: 18, height: 18, borderRadius: 9, backgroundColor: "#86efac", borderWidth: 2.5, borderColor: C.bg }} /> : null}
      {street ? <Text style={{ position: "absolute", right: 4, bottom: 2, fontSize: 8, color: "#cbd5e1" }}>© OpenStreetMap contributors</Text> : null}
      <LocalStreetMap enabled={mapMode() === "local"} model={{ from: A, to: B, shape, car: marks.car, person: marks.person, fromLabel: from, toLabel: to }} />
      <Text testID="route-source" style={{ position: "absolute", right: 5, top: 4, backgroundColor: C.bg, padding: 4, fontSize: 10, color: C.ink }}>
        {shape ? "Road route" : "Estimated path, not roads"}
      </Text>
    </View>
  );
}

// ---------- Live sharing engine (driver) ----------

type Share = { since: number; ride: Ride; api: Api; pos?: LatLon; busy?: boolean; error?: string | null; lastAttemptAt?: number };
const UNDERWAY_SHARE_MS = 12000;
export function shareDue(s: Pick<Share, "ride" | "lastAttemptAt">, now: number) {
  return s.ride.status !== "IN_PROGRESS" || s.lastAttemptAt == null || now - s.lastAttemptAt >= UNDERWAY_SHARE_MS;
}
const shares = new Map<string, Share>();
let pump: ReturnType<typeof setInterval> | null = null;

function simulated(s: Share): LatLon {
  const r = s.ride as Ride & { started_at?: string; driver_stage_at?: string };
  const [from, to] = ends(r);
  const a = POINTS[from], b = POINTS[to];
  const now = Date.now();
  const clamp = (f: number) => Math.min(1, Math.max(0, f));
  if (r.status === "IN_PROGRESS") {
    const t0 = Date.parse(r.started_at ?? "") || s.since;
    return routeAt(a, b, clamp((now - t0) / (Math.max(5, r.duration_min ?? 30) * 60000)));
  }
  if (r.driver_stage === "ARRIVED") return a;
  const start = approachStart(a);
  if (r.driver_stage === "EN_ROUTE") {
    const f = clamp((now - (Date.parse(r.driver_stage_at ?? "") || s.since)) / APPROACH_MS);
    return [start[0] + (a[0] - start[0]) * f, start[1] + (a[1] - start[1]) * f];
  }
  return start;
}

async function pushShares() {
  if (AppState.currentState === "background" || AppState.currentState === "inactive" || globalThis.document?.hidden) return;
  for (const [id, s] of shares) {
    if (s.busy) continue;
    if (!["ASSIGNED", "IN_PROGRESS"].includes(s.ride.status) || s.ride.pickup_change_pending ||
        (s.ride as Ride & { safety_review_required?: boolean }).safety_review_required) { shares.delete(id); continue; }
    const attemptAt = performance.now();
    if (!shareDue(s, attemptAt)) continue;
    s.lastAttemptAt = attemptAt;
    const p = simulated(s);
    s.busy = true;
    try {
      await s.api.post("/requests/{id}/location", { lat: p[0], lon: p[1], accuracy_m: 15, observed_at: new Date().toISOString(), source: "SIMULATOR" }, { id });
      s.pos = p;
      s.error = null;
    } catch (e) {
      s.error = (e as Error).message;
      if (/confirmed assignment|Opt in|safety review|session ended/i.test(s.error)) shares.delete(id);
    } finally {
      s.busy = false;
    }
  }
  if (!shares.size && pump) { clearInterval(pump); pump = null; }
}

async function startShare(api: Api, r: Ride) {
  await api.post("/requests/{id}/location-consent", { share: true }, { id: r.id });
  shares.set(r.id, { since: Date.now(), ride: r, api });
  if (!pump) pump = setInterval(pushShares, 3000);
  await pushShares();
}

async function stopShare(api: Api, r: Ride) {
  shares.delete(r.id);
  await api.post("/requests/{id}/location-consent", { share: false }, { id: r.id });
}

// ---------- RideCheck ----------
// Mid-trip, if the car's shared position stays put away from the drop-off, ask the rider if everything is OK.
// Worked out on this device from points it already sees; nothing is stored or sent.
export const RIDECHECK_MS = 4 * 60000;
function rideCheckMs() {
  try {
    return Number(globalThis.localStorage?.getItem("rg.ridecheck.ms")) || RIDECHECK_MS; // the stored value is a test setting
  } catch {
    return RIDECHECK_MS;
  }
}
const still = new Map<string, { at: LatLon; since: number; ok: boolean }>();
function stillFor(r: Ride, peer: LatLon | null, nearEnd: boolean, limit: number) {
  if (r.status !== "IN_PROGRESS" || !peer || nearEnd) { still.delete(r.id); return null; }
  let t = still.get(r.id);
  if (!t || milesBetween(t.at, peer) > 0.05) still.set(r.id, (t = { at: peer, since: Date.now(), ok: false }));
  const ms = Date.now() - t.since;
  return t.ok || ms < limit ? null : { minutes: Math.round(ms / 60000), dismiss: () => { t!.ok = true; } };
}

function RideCheck({ r, minutes, dismiss }: { r: Ride; minutes: number; dismiss: () => void }) {
  const [, redraw] = useState(0);
  return (
    <View testID="ridecheck" accessibilityRole="alert" style={{ gap: 8 }}>
      <Banner kind="warn">{`Your car hasn't moved for ${minutes} min. Everything OK?`}</Banner>
      <Row>
        <Button kind="ghost" label="I'm OK" onPress={() => { dismiss(); redraw((n) => n + 1); }} />
        <HelpButton r={r} compact />
      </Row>
    </View>
  );
}

// ---------- The map card on a live trip ----------

/** Map plus live location for an assigned or in-progress trip. */
export function TripTracker({ r, driver }: { r: Ride; driver: boolean }) {
  const { api, conn, toast, refresh } = useApp();
  const [from, to] = ends(r);
  const extra = r as Ride & { safety_review_required?: boolean };
  const underway = conn.mode === "pilot" && r.status === "IN_PROGRESS";
  const tracking = conn.mode === "pilot" && ["ASSIGNED", "IN_PROGRESS"].includes(r.status) && !r.pickup_change_pending && !extra.safety_review_required;
  const { data: received, error } = useLoad(async () => {
    if (!tracking) return null;
    const requestedAt = Date.now();
    const value = await api.get<LocationView>("/requests/{id}/location", r.id);
    return { value, requestedAt, rideId: r.id, api };
  }, [tracking, r.id, api]);
  const data = tracking && !error && received?.rideId === r.id && received.api === api ? received.value : null;
  const elapsed = received ? Math.max(0, Date.now() - received.requestedAt) : Infinity;
  const [, expiryTick] = useState(0);
  useEffect(() => {
    if (!data || !received) return;
    const remaining = data.fresh_for_ms - (Date.now() - received.requestedAt);
    if (remaining <= 0) return;
    const timer = setTimeout(() => expiryTick(n => n + 1), remaining);
    return () => clearTimeout(timer);
  }, [data, received]);
  let share = driver ? shares.get(r.id) : undefined;
  if (share && (!tracking || share.api !== api)) { shares.delete(r.id); share = undefined; }
  if (share) share.ride = r;
  const A = POINTS[from], B = POINTS[to];
  const peer = data?.peer_location && data.fresh_for_ms > elapsed ? ([data.peer_location.lat, data.peer_location.lon] as LatLon) : null;
  const car = driver ? share?.pos ?? null : peer;
  const marks: Marks = { car, person: driver ? peer : null, carTo: car && r.status !== "IN_PROGRESS" && r.driver_stage !== "ARRIVED" ? A : null };
  if (!tracking) {
    if (underway) { still.delete(r.id); return <Muted small testID="map-paused">Live map paused during trip</Muted>; }
    // Demo server: a simulated car moves toward the pickup, then along the route.
    const sim = conn.mode !== "pilot" && r.car_point && !extra.safety_review_required ? ([r.car_point.lat, r.car_point.lon] as LatLon) : null;
    const goTo = sim && r.status !== "IN_PROGRESS" && r.driver_stage === "EN_ROUTE" ? A : null;
    return (
      <View style={{ gap: 4 }}>
        {sim && goTo && r.car_point?.from
          ? <TripMap from={{ lat: r.car_point.from.lat, lon: r.car_point.from.lon, label: "Driver set off" }} to={{ lat: goTo[0], lon: goTo[1], label: "Pickup" }} marks={{ car: sim, carTo: goTo }} />
          : <TripMap from={from} to={to} marks={{ car: sim, carTo: goTo, shape: (r.route_shape as LatLon[] | undefined) ?? null }} />}
        {sim ? <Muted small testID="car-sim">Test car on a simulated route</Muted> : null}
      </View>
    );
  }
  const run = (fn: () => Promise<unknown>, done: string) => async () => {
    try { await fn(); toast(done); } catch (e) { toast((e as Error).message, true); } finally { refresh(); }
  };
  let status: string;
  let check: ReturnType<typeof stillFor> = null;
  if (!driver && peer && A && B && !underway) {
    const est = estimateTo(peer, A);
    status = est.miles < 0.3 ? "Your driver is at the pickup"
      : `About ${est.minutes} min to your pickup · ${est.miles.toFixed(1)} mi`;
    status += ` · updated ${data?.peer_age_seconds ?? 0}s ago${data?.peer_location?.source === "SIMULATOR" ? " · test route" : ""}`;
  } else if (peer) {
    const target = r.dropoff_point ? [r.dropoff_point.lat, r.dropoff_point.lon] as LatLon : B;
    if (!driver && underway) check = stillFor(r, peer, !!target && estimateTo(peer, target).miles < 0.3, rideCheckMs());
    status = (driver ? "Rider" : "Driver") + (data?.peer_location?.source === "SIMULATOR" ? " · Sample point" : " · Device point") +
      ` · ${Math.floor((data?.peer_age_seconds ?? 0) + elapsed / 1000)}s ago`;
  } else {
    if (!driver && underway) still.delete(r.id);
    status = (driver ? "Rider" : "Driver") + (data?.peer_status === "NOT_SHARED" ? " isn't sharing location" : " · no recent location");
  }
  return (
    <View style={{ gap: 8 }}>
      {check ? <RideCheck r={r} minutes={check.minutes} dismiss={check.dismiss} /> : null}
      {underway ? <Muted small testID="map-paused">Live map paused during trip</Muted> : <TripMap from={from} to={to} marks={marks} />}
      <Text testID="trip-eta" style={{ fontWeight: "700", color: peer ? C.ok : C.ink }}>{status}</Text>
      {error ? <Muted small>Location unavailable · {error}</Muted> : null}
      {driver ? (
        share ? (
          <>
            <Muted small>Your rider, and anyone they share the trip with, see your test route position while this app is open.{share.error ? " Last update failed: " + share.error : ""}</Muted>
            <Button kind="ghost" label="Stop sharing live location" onPress={run(() => stopShare(api, r), "Live location stopped")} />
          </>
        ) : (
          <Button kind="ghost" label="Share live location (test route)" onPress={run(() => startShare(api, r), "Sharing your live location with your rider")} />
        )
      ) : data?.sharing ? (
        <Button kind="ghost" label="Stop sharing" onPress={run(() => api.post("/requests/{id}/location-consent", { share: false }, { id: r.id }), "Sharing stopped")} />
      ) : A && !underway ? (
        <Button kind="ghost" label="Share sample pickup point" onPress={run(() => api.post("/requests/{id}/location-snapshot", {
          expected_version: r.version, share: true, lat: A[0], lon: A[1], accuracy_m: 25, observed_at: new Date().toISOString(), source: "SIMULATOR",
        }, { id: r.id }), "Point shared for up to 30 seconds")} />
      ) : null}
    </View>
  );
}

