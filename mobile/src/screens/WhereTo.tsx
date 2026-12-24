// SPDX-License-Identifier: AGPL-3.0-only
// "Where to?": book from your current location or any address, like other ride apps.
// Home (one big search button, ways to ride, airports, flash discounts, recent places)
// -> search (pickup and drop-off with suggestions) -> choose a ride (map, cars, one
// button). Mirrors renderWhereTo in web/app.html; prices come from POST /quotes.
import React, { useEffect, useRef, useState } from "react";
import { businessOf, useTravel } from "./Travel";
import { Platform, Pressable, TextInput, View } from "react-native";
import type { components } from "../api/schema";
import { useApp, useLoad } from "../app-context";
import { VEHICLE_NAMES, clock, count, maxBags, miles, money, shortLabel } from "../format";
import { Banner, Button, C, Card, H1, H2, Muted, Row, Segmented, Stepper, StickyBar, Text, s as ui , Field } from "../ui";
import { TripMap } from "./Tracking";
import { LocalStreetMap } from "./LocalStreetMap";
import { mapMode, setMapMode, roadShape, POINTS, type LatLon } from "../geo";
import { Icon } from "../icons";
import { ShareChoice, type Fallback, type ShareStops } from "./Sharing";
import { PayChoice, type PayWith } from "./Pay";
import { ComfortChoice, comfortField, NO_COMFORT } from "./Comfort";
import { useSavedPlaces, type SavedKind } from "../places";
import { DriverChoice, driverFields, type DriverPick } from "./Business";
import { FlightBox, flightField, newFlight, type FlightPick } from "./Flight";
import type { FlashListing } from "./Flash";
import { TimePicker } from "./Book";
import { WhoRides, proposeFor } from "./Guest";

export type Point = { lat: number; lon: number; label: string; area?: string | null; approximate?: boolean; pin?: boolean };
// #86: about 30 m per press of a "Move pickup pin" button (same as the web app).
const PIN_DEG = 0.0003;
type Quote = components["schemas"]["Quote"];

export const AIRPORT_POINTS: Point[] = [
  { lat: 29.9844, lon: -95.3414, label: "Bush Intercontinental Airport (IAH)", area: "IAH" },
  { lat: 29.6454, lon: -95.2789, label: "Hobby Airport (HOU)", area: "HOU" },
];

// Remember whether the rider prefers the test-place form (same key idea as the web app).
const PREF = "rg.mobile.book";
export function wantsTestPlaces(): boolean {
  try { return globalThis.localStorage?.getItem(PREF) === "places"; } catch { return false; }
}
export function setTestPlaces(on: boolean) {
  try { globalThis.localStorage?.setItem(PREF, on ? "places" : "address"); } catch { /* memory only */ }
}

// One search result from GET /geo/api/ or /geo/reverse (city and state come back already tidied).
type Feature = components["schemas"]["GeoResults"]["features"][number];
function featurePoint(f: Feature): Point {
  const p = f.properties;
  const street = [p.housenumber, p.street].filter(Boolean).join(" ");
  const first = p.name || street || p.city || "Unnamed place";
  const rest = [p.name && street ? street : "", p.city, p.state === "Texas" ? "TX" : p.state].filter(Boolean);
  const [lon, lat] = f.geometry.coordinates;
  return { lat, lon, label: [first, ...rest].join(", ").slice(0, 160), approximate: !!p.approximate };
}

function localMatches(q: string, recent: Point[]): Point[] {
  const text = q.trim().toLowerCase();
  const seen = new Set<string>();
  return [...AIRPORT_POINTS, ...recent].filter((p) => {
    const key = p.label.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return !text || key.includes(text) || (text.includes("airport") && !!p.area);
  }).slice(0, 5);
}

export function PlaceSearch({ label, value, onPick, recent, autoFocus }:
  { label: string; value: Point | null; onPick: (p: Point | null) => void; recent: Point[]; autoFocus?: boolean }) {
  const { api } = useApp();
  const [text, setText] = useState(value?.label ?? "");
  const [items, setItems] = useState<Point[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => setText(value?.label ?? ""), [value?.label]);
  const change = (t: string) => {
    setText(t);
    onPick(null);
    setNote(null);
    setItems(localMatches(t, recent));
    if (timer.current) clearTimeout(timer.current);
    if (t.trim().length < 3) return;
    timer.current = setTimeout(async () => {
      try {
        // Our server answers (backend/geocoding.py): it finds house numbers and keeps keys off the phone.
        const data = await api.geo("/geo/api/", { q: t.trim() });
        setItems([...localMatches(t, recent), ...(data.features ?? []).map(featurePoint)].slice(0, 8));
      } catch {
        setNote("Address search isn't reachable right now. Airports and recent places still work.");
      }
    }, 350);
  };
  return (
    <View style={{ gap: 4 }}>
      <TextInput testID={"where-" + label} accessibilityLabel={label} placeholder={label === "pickup" ? "Pickup address or place" : "Where to?"}
        value={text} onChangeText={change} autoFocus={autoFocus} onFocus={() => !value && setItems(localMatches(text, recent))}
        style={[ui.input, { fontWeight: "600" }]} />
      {!value ? items.map((p) => (
        <Pressable key={p.label} testID="suggestion" accessibilityRole="button" accessibilityLabel={p.label}
          onPress={() => { setItems([]); onPick(p); }} style={{ paddingVertical: 10, borderBottomWidth: 1, borderColor: C.line }}>
          <Text style={{ fontWeight: "700", color: C.ink }}>{p.label.split(",")[0]}</Text>
          <Muted small>{p.label.split(",").slice(1).join(",").trim()}</Muted>
          {p.approximate ? <Muted small>House number not on the map yet: we'll pin your street and show the driver your number</Muted> : null}
        </Pressable>
      )) : null}
      {note ? <Muted small>{note}</Muted> : null}
    </View>
  );
}

function availWords(o: { drivers_available?: number; pickup_eta_min?: number | null }) {
  if (!o.drivers_available) return "No drivers free · get offers";
  return count(o.drivers_available, "driver") + " free for this trip" + (o.pickup_eta_min ? " · pickup in " + o.pickup_eta_min + " min" : "");
}

export function WhereTo({ onTestPlaces }: { onTestPlaces: () => void }) {
  const [, refreshMapMode] = useState(0);
  const { data: travel } = useTravel();
  const biz = businessOf(travel);
  const [profileChoice, setProfile] = useState<"PERSONAL" | "BUSINESS" | null>(null);
  const work = !!biz && (profileChoice ?? travel?.default) === "BUSINESS";
  const { api, conn, toast, refresh, setTab } = useApp();
  const pilot = conn.mode === "pilot";
  const [pickup, setPickup] = useState<Point | null>(null);
  const [pinFrom, setPinFrom] = useState<Point | null>(null);
  const pinSeq = useRef(0);
  const [dropoff, setDropoff] = useState<Point | null>(null);
  const [searching, setSearching] = useState(false);
  const [later, setLater] = useState(false);
  const [payWith, setPayWith] = useState<PayWith>("EITHER");
  const [comfort, setComfort] = useState(NO_COMFORT);
  const who = (conn.mode === "demo" ? conn.actor : conn.session?.account.username) ?? "guest";
  const places = useSavedPlaces(api, who);
  const [note, setNote] = useState("");
  const [forWhom, setForWhom] = useState<"ME" | "OTHER">("ME");
  const [traveler, setTraveler] = useState("");
  const [notePickup, setNotePickup] = useState<string | null>(null);
  // Declared before savedAt uses it during render (it was after it: choosing a pickup crashed the screen).
  const saved = places.saved;
  const savedAt = (p: { lat: number; lon: number }) =>
    [saved.home, saved.work, ...places.others].find((x) => x && x.lat === p.lat && x.lon === p.lon);
  if (pickup && notePickup !== pickup.label && !pickup.pin) {   // #86: moving the pin keeps the note
    setNotePickup(pickup.label);
    setNote(savedAt(pickup)?.note ?? "");
  }
  const [saving, setSaving] = useState<SavedKind | null>(null);
  const [editPlaces, setEditPlaces] = useState(false);
  const [driverPick, setDriverPick] = useState<DriverPick>({ driver: "", policy: "FIRST" });
  const [flight, setFlight] = useState<FlightPick>(newFlight);
  const [laterAt, setLaterAt] = useState(() => new Date(Math.ceil((Date.now() + 60 * 60000) / (15 * 60000)) * 15 * 60000));
  const [vehicle, setVehicle] = useState("SEDAN");
  const [mode, setMode] = useState<"BOOK_NOW" | "OFFERS">("BOOK_NOW");
  const [seats, setSeats] = useState(1);
  const [bags, setBags] = useState(1);
  const [share, setShare] = useState<ShareStops>(0);
  const [fallback, setFallback] = useState<Fallback>("RIDE_ALONE");
  const [locating, setLocating] = useState(false);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const pickupAt = () => later ? laterAt : new Date(Math.ceil((Date.now() + 10 * 60000) / 60000) * 60000);
  const { data: rides } = useLoad(() => api.get<{ pickup_point?: Point | null; dropoff_point?: Point | null; created_at?: string }[]>("/requests"));
  const { data: flash } = useLoad(() => api.get<FlashListing[]>("/empty-legs"));
  const recent: Point[] = [];
  for (const r of [...(rides ?? [])].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))) {
    for (const p of [r.dropoff_point, r.pickup_point]) if (p && !recent.some((x) => x.label === p.label)) recent.push(p);
  }
  // Saved places come first in search suggestions too.
  for (const p of [...places.others, saved.work, saved.home]) if (p && !recent.some((x) => x.label === p.label)) recent.unshift(p);
  const deals = (flash ?? []).filter((l) => new Date(l.until).getTime() > Date.now());

  useEffect(() => {
    setQuote(null);
    setQuoteError(null);
    if (!pickup || !dropoff) return;
    let live = true;
    api.post<Quote>("/quotes", { pickup: { lat: pickup.lat, lon: pickup.lon, label: pickup.label },
      dropoff: { lat: dropoff.lat, lon: dropoff.lon, label: dropoff.label }, pickup_at: later ? pickupAt().toISOString() : null })
      .then((q) => { if (live) { setQuote(q); if (!q.options.some((o) => o.vehicle === vehicle)) setVehicle(q.options[0].vehicle); } })
      .catch((e: Error) => live && setQuoteError(e.message));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pickup?.lat, pickup?.lon, dropoff?.lat, dropoff?.lon, later, laterAt.getTime()]);   // the points, not their labels

  // #86: fine-tune the pickup. The point is exactly where the rider moved it; the label is the nearest address
  // the server's reverse search finds. The quote re-runs (the server checks the service area).
  const movePin = (dlat: number, dlon: number) => {
    if (!pickup) return;
    const from = pickup.pin ? pinFrom : pickup;
    if (!pickup.pin) setPinFrom(pickup);
    const next: Point = { lat: +(pickup.lat + dlat * PIN_DEG).toFixed(5), lon: +(pickup.lon + dlon * PIN_DEG).toFixed(5),
      label: ("Pin near " + shortLabel((from ?? pickup).label)).slice(0, 160), pin: true };
    const seq = ++pinSeq.current;
    setPickup(next);
    api.geo("/geo/reverse", { lat: next.lat, lon: next.lon }).then((data) => {
      const f = data.features?.[0];
      if (f && pinSeq.current === seq) setPickup((cur) => cur && cur.pin && cur.lat === next.lat && cur.lon === next.lon
        ? { ...cur, label: ("Pin near " + featurePoint(f).label).slice(0, 160) } : cur);
    }).catch(() => { /* keep "Pin near …" */ });
  };
  const unpin = () => { pinSeq.current++; if (pinFrom) setPickup(pinFrom); setPinFrom(null); };

  const useHere = () => {
    const geo = (globalThis.navigator as Navigator | undefined)?.geolocation;
    if (!geo) return toast("This phone can't share its location here. Type your pickup instead.", true);
    if (typeof window !== "undefined" && window.isSecureContext === false) return toast("Your location needs a secure (https) page. Type your pickup instead.", true);
    setLocating(true);
    geo.getCurrentPosition(async (pos) => {
      const here: Point = { lat: +pos.coords.latitude.toFixed(5), lon: +pos.coords.longitude.toFixed(5), label: "Current location" };
      try {
        const data = await api.geo("/geo/reverse", { lat: here.lat, lon: here.lon });
        if (data.features?.[0]) here.label = featurePoint(data.features[0]).label;
      } catch { /* keep "Current location" */ }
      setPickup(here);
      setLocating(false);
    }, (err) => {
      setLocating(false);
      toast(err.code === 1 ? "Location is off for this site. Type your pickup instead." : "We couldn't find your location. Type your pickup instead.", true);
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
  };

  const testPlaces = <Button kind="ghost" label="Pick a test place instead" onPress={() => { setTestPlaces(true); onTestPlaces(); }} />;
  const place = (icon: string, title: string, sub: string | null, onPress: () => void, deal?: string, testID?: string) => (
    <Pressable key={title + (sub ?? "")} testID={testID} accessibilityRole="button" accessibilityLabel={title} onPress={onPress}
      style={{ flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 12, borderBottomWidth: 1, borderColor: C.line }}>
      <View style={{ width: 40, height: 40, borderRadius: 13, backgroundColor: "rgba(56,189,248,0.10)", borderWidth: 1, borderColor: "rgba(56,189,248,0.18)", alignItems: "center", justifyContent: "center" }}>
        <Icon name={icon} size={20} color="#7dd3fc" />
      </View>
      <View style={{ flex: 1, gap: 2 }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>{title}</Text>
        {sub ? <Muted small>{sub}</Muted> : null}
        {deal ? <Text style={{ color: "#fdba74", fontWeight: "700", fontSize: 13 }}>{deal}</Text> : null}
      </View>
      <Text style={{ color: C.muted, fontSize: 20 }}>›</Text>
    </Pressable>
  );

  // 0. Saving Home or Work: one search field, kept on this device.
  if (saving) {
    const name = saving === "home" ? "Home" : "Work";
    return (
      <View style={{ gap: 14 }}>
        <Row><Button kind="ghost" label="‹ Back" onPress={() => setSaving(null)} /></Row>
        <H1>{name === "Home" ? "Save Home" : "Save Work"}</H1>
        <Card>
          <PlaceSearch label={name + " address"} value={null} recent={recent} autoFocus
            onPick={(p) => {
              if (!p) return;
              const kind = saving;
              setSaving(null);
              setEditPlaces(false);
              places.save(kind, p).then(() => toast(name + " saved.")).catch((e: Error) => toast(e.message, true));
            }} />
        </Card>
        <Muted small>Saved on your account, private to you. You can change or remove it any time.</Muted>
      </View>
    );
  }

  // 1. Home
  if (!searching && !(pickup && dropoff)) {
    const open = () => setSearching(true);
    const tiles: [string, string, () => void][] = [
      ["car", "Ride", open],
      ["plane", "Airport", () => { setDropoff(AIRPORT_POINTS[0]); setSearching(!pickup); }],
      ["calendar", "Reserve", () => { setLater(true); open(); }],
      ["users", "Share & save", () => { setMode("OFFERS"); setShare(1); open(); }],
    ];
    return (
      <View style={{ gap: 14 }}>
        <H1>Where to?</H1>
        {Platform.OS === "web" ? (mapMode() === "local" ? (
          <View style={{ height: 230, borderRadius: 14, overflow: "hidden", backgroundColor: C.surface }}>
            <Muted small>Local map preview unavailable if WebGL or map assets are blocked.</Muted>
            <LocalStreetMap enabled model={{ from: pickup ? [pickup.lat, pickup.lon] : (POINTS.Katy as LatLon), fromLabel: pickup ? shortLabel(pickup.label) : "Test area: Katy" }} />
            <Text style={{ position: "absolute", top: 8, left: 8, backgroundColor: C.bg, padding: 5, fontSize: 12, color: C.ink }}>{pickup ? "Pickup area" : "Test area · Katy"}</Text>
          </View>
        ) : <Button kind="ghost" testID="show-local-map" label="Show street map on this device" onPress={() => { setMapMode("local"); refreshMapMode(v => v + 1); }} />) : null}
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8, padding: 6, borderRadius: 22, backgroundColor: C.surface, borderWidth: 1, borderColor: "#2a3650" }}>
          <Pressable testID="where-open" accessibilityRole="button" accessibilityLabel="Where to?" onPress={open}
            style={{ flex: 1, minHeight: 50, flexDirection: "row", alignItems: "center", gap: 12, paddingHorizontal: 14 }}>
            <Icon name="search" size={22} color={C.glowA} />
            <Text style={{ fontSize: 20, fontWeight: "700", color: C.muted }}>Where to?</Text>
          </Pressable>
          <Pressable accessibilityRole="button" accessibilityLabel={later ? "Later" : "Now"} accessibilityState={{ selected: later }} onPress={() => setLater(!later)}
            style={{ minHeight: 44, paddingHorizontal: 14, borderRadius: 999, justifyContent: "center", backgroundColor: later ? C.raised : C.field, borderWidth: 1, borderColor: later ? C.edge : "#2a3650" }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
              <Icon name="calendar" size={16} color={later ? C.white : C.ink} />
              <Text style={{ fontWeight: "700", color: later ? C.white : C.ink }}>{later ? "Later" : "Now"}</Text>
            </View>
          </Pressable>
        </View>
        {later ? <TimePicker label="Pickup time" value={laterAt} onChange={setLaterAt} /> : null}
        <Pressable testID="where-here" accessibilityRole="button" onPress={() => (pickup ? setSearching(true) : useHere())}
          style={{ flexDirection: "row", alignItems: "center", gap: 10, paddingVertical: 4 }}>
          <View style={{ width: 10, height: 10, borderRadius: 5, backgroundColor: C.glowA }} />
          <Text style={{ fontWeight: "600", color: C.ink }}>{locating ? "Finding you…" : pickup ? "Pickup: " + shortLabel(pickup.label) : "Pickup: use my current location"}</Text>
        </Pressable>
        <View accessibilityRole="radiogroup" accessibilityLabel="Ways to ride" style={{ flexDirection: "row", gap: 8 }}>
          {tiles.map(([icon, name, onPress]) => (
            <Pressable key={name} accessibilityRole="button" accessibilityLabel={name} onPress={onPress}
              style={{ flex: 1, alignItems: "center", gap: 8, paddingTop: 12, paddingBottom: 10, minHeight: 96, borderRadius: 18, backgroundColor: "#151b2b", borderWidth: 1, borderColor: "rgba(255,255,255,0.07)", borderTopColor: "rgba(255,255,255,0.12)" }}>
              <View style={{ width: 46, height: 46, borderRadius: 15, backgroundColor: "rgba(129,140,248,0.12)", borderWidth: 1, borderColor: "rgba(129,140,248,0.22)", alignItems: "center", justifyContent: "center" }}>
                <Icon name={icon} size={22} color="#a5b4fc" />
              </View>
              <Text style={{ fontSize: 13, fontWeight: "700", color: C.ink, textAlign: "center" }}>{name}</Text>
            </Pressable>
          ))}
        </View>
        <H2>Places</H2>
        <Card style={{ paddingVertical: 4, gap: 0 }}>
          {([["home", "Home"], ["work", "Work"]] as [SavedKind, string][]).map(([kind, name]) => {
            const p = saved[kind];
            return p && !editPlaces
              ? place(kind, name, shortLabel(p.label), () => { setDropoff({ ...p, area: null }); setSearching(!pickup); }, undefined, "saved-" + kind)
              : place(kind, p ? "Change " + name : "Add " + name, p ? shortLabel(p.label) : "Save an address for one-tap booking",
                () => setSaving(kind), undefined, "save-" + kind);
          })}
          {places.others.map((p) => editPlaces ? (
            <Row key={p.id}>
              <Muted>{p.name}</Muted>
              <Button kind="ghost" label="Delete" onPress={() => places.remove(p).catch((e: Error) => toast(e.message, true))} />
            </Row>
          ) : place("star", p.name ?? p.label, shortLabel(p.label), () => { setDropoff({ lat: p.lat, lon: p.lon, label: p.label, area: null }); setSearching(!pickup); }, undefined, "place-" + p.id))}
          {AIRPORT_POINTS.map((a) => {
            const deal = deals.find((l) => l.airport === a.area);
            return place("plane", a.label, deal ? null : "Airport pickup or drop-off",
              () => { if (deal) { setPickup(a); setSearching(true); } else { setDropoff(a); setSearching(!pickup); } },
              deal ? `↘ Empty car leaving ${deal.airport} for ${deal.zone} · save ${deal.discount_percent}%` : undefined,
              deal ? "flash-airport" : undefined);
          })}
          {recent.filter((p) => p !== saved.home && p !== saved.work && !places.others.includes(p)).slice(0, 4).map((p) => place("clock", p.label.split(",")[0], p.label.split(",").slice(1).join(",").trim(),
            () => { setDropoff(p); setSearching(!pickup); }))}
        </Card>
        {places.hasDevicePlaces && places.loaded ? (
          <Card>
            <Muted>Home or Work is saved only on this device. Move it to your account to use it everywhere?</Muted>
            <Button label="Move to my account" onPress={() => places.moveFromDevice().then(() => toast("Moved to your account.")).catch((e: Error) => toast(e.message, true))} />
          </Card>
        ) : null}
        {saved.home || saved.work || places.others.length ? (
          <Row>
            <Muted small>Saved on your account, private to you.</Muted>
            <Button kind="ghost" label={editPlaces ? "Done" : "Edit"} onPress={() => setEditPlaces(!editPlaces)} />
            {editPlaces ? <Button kind="ghost" label="Remove Home and Work" onPress={async () => {
              try { await places.save("home", null); await places.save("work", null); } catch (e) { toast((e as Error).message, true); }
              setEditPlaces(false); }} /> : null}
          </Row>
        ) : null}
        {testPlaces}
      </View>
    );
  }

  // 2. Search
  if (!(pickup && dropoff)) {
    return (
      <View style={{ gap: 14 }}>
        <Row style={{ justifyContent: "space-between" }}>
          <Button kind="ghost" label="‹ Back" onPress={() => setSearching(false)} />
          <Muted small>{later ? clock(laterAt.toISOString()) : "Now"}</Muted>
        </Row>
        <Card>
          <PlaceSearch label="pickup" value={pickup} onPick={setPickup} recent={recent} autoFocus={!pickup} />
          {!pickup ? <Button kind="ghost" testID="where-here-search" label={locating ? "Finding you…" : "Use my current location"} onPress={useHere} /> : null}
          <PlaceSearch label="dropoff" value={dropoff} onPick={setDropoff} recent={recent} autoFocus={!!pickup} />
        </Card>
        {dropoff && !pickup ? <Muted>Add your pickup address to see prices to {dropoff.label.split(",")[0]}.</Muted>
          : pickup && !dropoff ? <Muted>Now add where you're going.</Muted> : null}
        {testPlaces}
      </View>
    );
  }

  // 3. Choose a ride
  const at = pickupAt();
  const from: Point = { ...pickup, area: quote?.direction === "FROM_AIRPORT" ? quote.airport : null };
  const to: Point = { ...dropoff, area: quote?.direction === "TO_AIRPORT" ? quote.airport : null };
  const options = quote?.options ?? [];
  const pick = options.find((o) => o.vehicle === vehicle) ?? options[0];
  const canBookNow = !!quote?.book_now_available && pick?.book_now_total_cents !== undefined;
  const how = canBookNow ? mode : "OFFERS";
  const deal = quote && deals.find((l) => quote.direction === "FROM_AIRPORT" && l.airport === quote.airport && l.zone === quote.to_area);

  async function book() {
    if (!pick) return;
    if (!pilot && quote?.direction === "FROM_AIRPORT" && !flight.found && !flight.landed) { toast("Add your flight first: we track it for your pickup.", true); return; }
    const command = {
      origin: { lat: pickup!.lat, lon: pickup!.lon, label: pickup!.label },
      destination: { lat: dropoff!.lat, lon: dropoff!.lon, label: dropoff!.label },
      pickup_at: pickupAt().toISOString(), return_at: null, vehicle: pick.vehicle, seats, bags, price_mode: how,
      pay_with: pilot ? "IN_APP" : payWith, ...(pilot ? {} : driverFields(driverPick)),
      ...(!pilot && quote?.direction === "FROM_AIRPORT" ? flightField(flight) : {}), ...comfortField(comfort),
      ...(work ? { trip_profile: { profile: "BUSINESS" as const, purpose: null } } : {}),
      ...(note.trim() ? { pickup_note: note.trim() } : {}),
    };
    if (forWhom === "OTHER") {
      try {
        const sent = await proposeFor(api, traveler, command);
        toast("Sent to " + sent.traveler_name + ". Nothing is booked until they accept.");
        setPickup(null); setDropoff(null); setSearching(false); setTab("trips");
      } catch (e) { toast((e as Error).message, true); } finally { refresh(); }
      return;
    }
    const action = "where:" + JSON.stringify({ ...command, pickup_at: command.pickup_at.slice(0, 16) });
    try {
      const booked = await api.post<{ ride_ids: string[] }>("/itineraries", { request_id: api.keyFor(action), ...command });
      api.forget(action);
      // #91: a saved pickup place remembers the note used with it.
      const home = savedAt(pickup!);
      const used = note.trim() || null;
      if (home?.id && used !== (home.note ?? null)) {
        api.post("/saved-places/{id}/update", { request_id: "place-note-" + Date.now(), expected_version: home.version, pickup_note: used }, { id: home.id }).catch(() => {});
      }
      if (how === "OFFERS" && share > 0 && !pilot) {
        for (const rid of booked.ride_ids) {
          await api.post("/requests/{id}/share-ride", { max_stops: share, if_no_match: fallback }, { id: rid, action: `share-ride:${rid}:${share}` });
        }
      }
      toast(how === "BOOK_NOW" ? "Booked at a fixed price. The first driver to accept is on the way." : "Ride requested. Drivers are sending offers.");
      setPickup(null);
      setDropoff(null);
      setSearching(false);
      setTab("trips");
    } catch (e) {
      const err = e as Error & { status?: number };
      if (err.status && err.status < 500) api.forget(action);
      toast(err.status === 0 ? "We couldn't confirm the booking. Check Trips before trying again." : err.message, true);
    } finally {
      refresh();
    }
  }

  return (
    <View style={{ gap: 12 }}>
      <View>
        <TripMap from={from} to={to} marks={{ shape: quote?.distance_source === "ROAD" ? roadShape(quote.route_shape) : null }} />
        <Pressable accessibilityRole="button" accessibilityLabel="Change places" onPress={() => { setDropoff(null); setSearching(true); }}
          style={{ position: "absolute", top: 10, left: 10, width: 40, height: 40, borderRadius: 14, backgroundColor: "rgba(17,24,39,0.92)", borderWidth: 1, borderColor: "#2a3650", alignItems: "center", justifyContent: "center" }}>
          <Text style={{ color: C.white, fontSize: 22 }}>‹</Text>
        </Pressable>
      </View>
      <View style={{ gap: 2 }}>
        <Text style={{ fontSize: 18, fontWeight: "800", color: C.ink }}>{shortLabel(pickup.label) + " → " + shortLabel(dropoff.label)}</Text>
        {quote ? <Muted small>{miles(quote.distance_miles10) + " · " + (quote.duration_traffic_min && quote.duration_traffic_min > quote.duration_min
          ? quote.duration_min + "–" + quote.duration_traffic_min + " min" : quote.duration_min + " min")}</Muted> : null}
        {quote?.traffic && quote.traffic !== "FREE" ? <Muted small testID="traffic">{(quote.traffic === "HEAVY" ? "Rush hour: " : "Some traffic: ") + "typical for this time. The price doesn't change."}</Muted> : null}
      </View>
      {pickup.pin ? <Banner>{"Pickup set by pin: " + pickup.label + ". Check it's the right spot: the driver comes here."}</Banner> : null}
      <Row style={{ alignItems: "center", gap: 6 }}>
        <Muted small>Move pickup pin</Muted>
        <View style={{ flex: 1 }} />
        {([["↑", "north", 1, 0], ["↓", "south", -1, 0], ["←", "west", 0, -1], ["→", "east", 0, 1]] as const).map(([glyph, dir, a, b]) => (
          <Pressable key={dir} accessibilityRole="button" accessibilityLabel={"Move pickup pin " + dir + " about 30 m"} testID={"pin-" + dir}
            onPress={() => movePin(a, b)}
            style={{ width: 44, height: 44, borderRadius: 12, borderWidth: 1, borderColor: "#2a3650", backgroundColor: C.surface, alignItems: "center", justifyContent: "center" }}>
            <Text style={{ fontSize: 18, color: C.ink }}>{glyph}</Text>
          </Pressable>
        ))}
      </Row>
      {pickup.pin ? <Button kind="ghost" label="Put the pin back" onPress={unpin} testID="pin-undo" /> : null}
      {quoteError ? <Banner kind="warn">{quoteError}</Banner> : null}
      {!quote && !quoteError ? <Muted>Finding prices…</Muted> : null}
      {deal ? <Banner kind="warn">{`↘ A driver heading to ${deal.zone} offers ${deal.discount_percent}% off. Choose Get offers to receive it.`}</Banner> : null}
      {options.map((o) => {
        const on = o.vehicle === pick?.vehicle;
        return (
          <Pressable key={o.vehicle} testID={"car-" + o.vehicle} accessibilityRole="radio" accessibilityState={{ selected: on }}
            accessibilityLabel={`${VEHICLE_NAMES[o.vehicle]} ${money(o.book_now_total_cents ?? o.suggested_total_cents)}`}
            onPress={() => { setVehicle(o.vehicle); setSeats(Math.min(seats, o.seats)); }}
            style={{ flexDirection: "row", alignItems: "center", gap: 12, padding: 12, borderRadius: 16, borderWidth: on ? 1.5 : 1,
              borderColor: on ? C.glowB : "#222d44", backgroundColor: on ? C.raised : C.surface }}>
            <View style={{ width: 44, height: 44, borderRadius: 14, backgroundColor: "rgba(56,189,248,0.10)", alignItems: "center", justifyContent: "center" }}>
              <Icon name="car" size={26} color={on ? "#7dd3fc" : C.ink2} />
            </View>
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={{ fontWeight: "700", color: C.ink }}>{`${VEHICLE_NAMES[o.vehicle]} · ${count(o.seats, "seat")} · ${count(o.bags, "bag")}`}</Text>
              {o.drivers_available !== undefined ? <Muted small testID={"avail-" + o.vehicle}>{availWords(o)}</Muted> : null}
              <Muted small>{"Arrive about " + clock(new Date(at.getTime() + (quote?.duration_traffic_min ?? quote?.duration_min ?? 0) * 60000).toISOString())}</Muted>
            </View>
            <View style={{ alignItems: "flex-end", gap: 2 }}>
              <Text testID="book-now-price" style={{ fontWeight: "800", fontSize: 18, color: C.ink }}>{money(o.book_now_total_cents ?? o.suggested_total_cents)}</Text>
              <Muted small>{"Offers ≤ " + money(o.max_total_cents)}</Muted>
            </View>
          </Pressable>
        );
      })}
      {(quote?.unavailable_classes ?? []).map((u) => <Muted small key={u.vehicle} testID={"car-off-" + u.vehicle}>{u.reason}</Muted>)}
      {pick ? (
        <>
          <Segmented label="How to book" value={how} onChange={setMode}
            options={canBookNow ? [["BOOK_NOW", "Book now " + money(pick.book_now_total_cents!)], ["OFFERS", "Get offers"]] : [["OFFERS", "Get offers"]]} />
          <Muted small>{how === "BOOK_NOW" ? "Fixed price from the public rate card. The first driver to accept gets your ride."
            : `Nearby drivers send their own prices, never more than ${money(pick.max_total_cents)}. You choose one.`}</Muted>
          {how === "OFFERS" && !pilot ? <ShareChoice stops={share} setStops={setShare} fallback={fallback} setFallback={setFallback} privateOnly={false} /> : null}
          {pilot ? null : <PayChoice value={payWith} onChange={setPayWith} />}
          <ComfortChoice value={comfort} onChange={setComfort} />
          {pilot ? null : <DriverChoice value={driverPick} onChange={setDriverPick} />}
          {!pilot && quote?.direction === "FROM_AIRPORT" ? <FlightBox value={flight} onChange={setFlight} airport={quote.airport ?? "IAH"}
            setPickup={(d) => { setLater(true); setLaterAt(d); }} /> : null}
          <Row>
            <Stepper label="Riders" value={seats} min={1} max={pick.seats} unit={["rider", "riders"]} onChange={(n) => { setSeats(n); setBags(Math.min(bags, maxBags(pick.vehicle, n))); }} />
            <Stepper label="Bags" value={bags} min={0} max={maxBags(pick.vehicle, seats)} unit={["bag", "bags"]} onChange={setBags} />
          </Row>
          <StickyBar trip={quote ? `About ${(quote.distance_miles10 / 10).toFixed(1)} mi · ${quote.duration_min} min drive` : null}>
          <Row style={{ flexWrap: "nowrap" }}>
            <Pressable testID="profile-chip" accessibilityRole="switch" accessibilityState={{ checked: work, disabled: !biz }} disabled={!biz}
              accessibilityLabel={work ? "Business ride" : "Personal ride"} onPress={() => setProfile(work ? "PERSONAL" : "BUSINESS")}
              style={{ minHeight: 48, paddingHorizontal: 12, borderRadius: 12, borderWidth: 1, borderColor: work ? C.glowB : "#2a3650",
                backgroundColor: work ? "rgba(167,139,250,0.14)" : C.surface, justifyContent: "center", maxWidth: 160 }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                <Icon name={work ? "briefcase" : "user"} size={16} color={C.ink} />
                <Text numberOfLines={1} style={{ fontWeight: "700", color: C.ink, flexShrink: 1 }}>{work ? "Business · " + biz!.company : "Personal"}</Text>
              </View>
            </Pressable>
            <View style={{ flex: 1 }}>
              <WhoRides forWhom={forWhom} setForWhom={setForWhom} traveler={traveler} setTraveler={setTraveler} />
              <Field label="Note for the driver (optional)" value={note} onChangeText={setNote} maxLength={200}
                placeholder="Gate code, which door, where to wait" testID="where-note" />
              <Button kind="accent" testID="where-book" label={how === "BOOK_NOW" ? "Book now · " + money(pick.book_now_total_cents!) : "Get offers"} onPress={book} />
            </View>
          </Row>
          </StickyBar>
          {quote ? <Muted small>{quote.notice ?? ""}</Muted> : null}
        </>
      ) : null}
      {testPlaces}
    </View>
  );
}

