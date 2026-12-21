// SPDX-License-Identifier: AGPL-3.0-only
// Driver cars: add a car, see the classes it fits, switch cars, keep it registered, reviewed and clean.
// Test mode: VINs are SAMPLE (1RGTEST…) and photos are test fixtures. A real build uses the camera.
import React, { useEffect, useState } from "react";
import { View } from "react-native";
import type { components } from "../api/schema";
import type { Ride } from "../api/client";
import { useAct, useApp, useLoad } from "../app-context";
import { Banner, Button, C, Card, Chip, Choices, Field, H2, Muted, Row, Text } from "../ui";

type Vehicle = components["schemas"]["Vehicle"];
type Classes = components["schemas"]["CarClasses"];

const STATUS: Record<string, string> = { SUBMITTED: "With the co-op team", APPROVED: "Approved", NEEDS_CHANGES: "Needs changes",
  NOT_ELIGIBLE: "Not eligible for rides", PAUSED: "Paused", RETIRED: "Removed" };
const DUE: Record<string, string> = { REGISTRATION: "Registration", INSURANCE: "Insurance", ANNUAL_REVIEW: "Yearly car review", EMISSIONS: "Emissions test" };
const HOLD: Record<string, string> = { CLEANLINESS: "Riders reported the car wasn't clean", DAMAGE: "A rider reported damage",
  DIFFERENT_CAR: "A rider said it wasn't the listed car", DOCUMENTS: "A document needs checking", OTHER: "The co-op team paused this car" };
export const CLASS_LABEL: Record<string, string> = { SEDAN: "Standard", COMFORT: "Comfort", XL: "XL", SUV: "SUV", PREMIUM: "Premium" };
const TIER: Record<string, string> = { STANDARD: "Standard", BUSINESS: "Business", EXECUTIVE: "Executive" };
const inDays = (n: number) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);
const cap = (s: string) => s.toLowerCase().replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const BODIES = ["SEDAN", "HATCHBACK", "WAGON", "SUV", "MINIVAN", "PICKUP", "VAN", "COUPE", "CONVERTIBLE"] as const;
const COLOURS = ["BLACK", "WHITE", "SILVER", "GRAY", "BLUE", "RED", "GREEN", "BROWN", "BEIGE", "GOLD", "OTHER"] as const;

// A synthetic VIN with a correct check digit, so the sample car passes the same checks as a real one.
export function sampleVin(year: number, prefix = "1RGTEST0", plant = "H"): string {
  const val = (c: string) => (/\d/.test(c) ? +c : "ABCDEFGH".includes(c) ? "ABCDEFGH".indexOf(c) + 1 : "JKLMN".includes(c) ? "JKLMN".indexOf(c) + 1
    : c === "P" ? 7 : c === "R" ? 9 : "STUVWXYZ".indexOf(c) + 2);
  const W = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2];
  const years = "ABCDEFGHJKLMNPRSTVWXY123456789";
  const body = prefix + "0" + years[(year - 1980) % 30] + plant + "9" + String(Math.floor(Math.random() * 1e5)).padStart(5, "0");
  const sum = [...body].reduce((t, c, i) => t + val(c) * W[i], 0) % 11;
  return body.slice(0, 8) + (sum === 10 ? "X" : String(sum)) + body.slice(9);
}

function CarRow({ v }: { v: Vehicle }) {
  const { api } = useApp();
  const act = useAct();
  const c = v.car;
  const today = inDays(0);
  const send = (kind: "DOCUMENTS" | "ANNUAL_REVIEW" | "HOLD_FIX") => act(() => api.post("/vehicles/{id}/update", {
    expected_version: v.version, kind, photos: "VALID_TEST_PHOTOS", registration_until: inDays(365), insurance_until: inDays(182), emissions_until: inDays(365),
  }, { id: v.id, action: `vehicle-update:${v.id}:${kind}:${v.version}` }), "Sent. The co-op team will check it.");
  const held = v.holds.filter((h) => h.status === "ACTIVE");
  return (
    <View style={{ gap: 6, paddingVertical: 6, borderTopWidth: 1, borderTopColor: C.line }} testID={"car-" + v.id}>
      <Row>
        <View style={{ flex: 1 }}>
          <Text style={{ fontWeight: "700", color: C.ink }}>{`${c.model_year} ${cap(c.make)} ${c.model}`}</Text>
          <Muted small>{`${cap(c.exterior_color)} · ${c.plate} · ${c.passenger_seats} seats`}</Muted>
        </View>
        <View style={{ alignItems: "flex-end", gap: 4 }}>
          <Chip ok={v.status === "APPROVED"} warn={["PAUSED", "NEEDS_CHANGES", "NOT_ELIGIBLE"].includes(v.status)}>{STATUS[v.status] ?? v.status}</Chip>
          {v.active ? <Chip ok>Driving now</Chip> : null}
        </View>
      </Row>
      {v.approved_classes.length ? <Text style={{ color: C.ink }}>{"Classes: " + v.approved_classes.map((k) => CLASS_LABEL[k]).join(", ")}</Text> : null}
      {(v.proposed.not_eligible ?? []).map((t) => <Banner key={t} kind="warn">{t}</Banner>)}
      {held.map((h) => <Banner key={h.reason} kind="warn">{(HOLD[h.reason] ?? h.reason) + ". Paused until it's fixed."}</Banner>)}
      {v.status !== "NOT_ELIGIBLE" ? (v.due ?? []).filter((d) => d.until <= inDays(30)).map((d) => (
        <Banner key={d.what} kind="warn">{`${DUE[d.what] ?? d.what} ${d.until < today ? "ended" : "ends"} ${d.until}`}</Banner>
      )) : null}
      {v.pending ? <Muted small>Update with the co-op team</Muted> : null}
      <Row style={{ flexWrap: "wrap", gap: 6, justifyContent: "flex-start" }}>
        {v.status === "APPROVED" && !v.active ? <Button label="Drive this car" testID={"activate-" + v.id}
          onPress={act(() => api.post("/vehicles/{id}/activate", { expected_version: v.version }, { id: v.id, action: `vehicle-activate:${v.id}:${v.version}` }),
            "You're driving this car now.")} /> : null}
        {!v.pending && held.length ? <Button label="Send clean-car photos (test)" onPress={send("HOLD_FIX")} /> : null}
        {!v.pending && ["APPROVED", "PAUSED", "NEEDS_CHANGES"].includes(v.status) ? <Button kind="ghost" label="Send renewed documents (test)" onPress={send("DOCUMENTS")} /> : null}
        {!v.pending && v.annual_review_until && v.annual_review_until <= inDays(60) ? <Button kind="ghost" label="Yearly car review (test)" onPress={send("ANNUAL_REVIEW")} /> : null}
        <Button kind="ghost" label="Remove" onPress={act(() => api.post("/vehicles/{id}/retire", { expected_version: v.version }, { id: v.id, action: `vehicle-retire:${v.id}:${v.version}` }))} />
      </Row>
    </View>
  );
}

type Lookup = components["schemas"]["VinLookup"];
const SAMPLES: [string, number, string, string][] = [["Sample minivan", 2022, "5TDYRKEC", "S"], ["Sample electric SUV", 2025, "7SAYGDED", "A"],
  ["Sample, choose details", 2023, "1RGTEST0", "H"]];
const MAKES = ["ACURA", "AUDI", "BMW", "CADILLAC", "CHEVROLET", "FORD", "GENESIS", "HONDA", "HYUNDAI", "KIA", "LEXUS", "LINCOLN", "MAZDA",
  "MERCEDES-BENZ", "NISSAN", "SUBARU", "TESLA", "TOYOTA", "VOLKSWAGEN", "VOLVO", "OTHER"];
const FUEL: Record<string, string> = { GAS: "Gas", HYBRID: "Hybrid", PLUG_IN_HYBRID: "Plug-in hybrid", EV: "Electric" };
const SOURCE: Record<string, string> = { NHTSA: "From the U.S. NHTSA VIN database", TEST: "From the test VIN lookup", SAMPLE: "Sample VIN" };
const opts = (values: readonly (string | number)[], name?: (v: string) => string) =>
  values.map((v) => [String(v), name ? name(String(v)) : typeof v === "number" ? String(v) : cap(String(v))] as [string, string]);

// Adding a car starts with the VIN. What the VIN says is filled in and locked; the rest is chosen from lists.
function AddCar({ onDone }: { onDone: () => void }) {
  const { api } = useApp();
  const act = useAct();
  const year = new Date().getFullYear();
  const [vin, setVin] = useState("");
  const [look, setLook] = useState<Lookup | string | null>(null);
  const [f, setF] = useState({ plate: "", make: "TOYOTA", model: "", model_year: String(year - 2), passenger_seats: "4", doors: "4", fuel: "HYBRID",
    body: "SEDAN", exterior_color: "BLACK", interior_color: "BLACK", interior: "CLOTH", county: "HARRIS" });
  const [fit, setFit] = useState<Classes | string | null>(null);
  const set = (k: keyof typeof f) => (value: string) => setF((x) => ({ ...x, [k]: value }));
  const lookUp = async (raw: string, plate?: string) => {
    const v = raw.toUpperCase().replace(/[^A-Z0-9]/g, "");
    setVin(v);
    if (plate) setF((x) => ({ ...x, plate }));
    if (v.length !== 17) return;
    try {
      const out = await api.get<Lookup>("/vehicles/vin/{id}", v);
      setLook(out);
      setF((x) => {
        const next = { ...x };
        for (const k of out.locked) (next as Record<string, string>)[k] = String(out[k as keyof Lookup]);
        if (!out.locked.includes("passenger_seats") && out.seat_choices.length && !out.seat_choices.includes(Number(x.passenger_seats))) next.passenger_seats = String(out.seat_choices[0]);
        return next;
      });
    } catch (e) { setLook((e as Error).message); }
  };
  const L = typeof look === "object" ? look : null;
  const blocked = typeof look === "string" || (L && L.source && L.source !== "SAMPLE" && !L.found);
  const locked = new Set(L?.locked ?? []);
  const car = { ...f, vin, plate: f.plate.toUpperCase(), model_year: Number(f.model_year), passenger_seats: Number(f.passenger_seats), doors: Number(f.doors),
    plate_state: "TX", title: "CLEAN", commercial_markings: false, wheelchair_ramp: false };
  useEffect(() => {
    if (!L || blocked) { setFit(null); return; }
    api.post<Classes>("/vehicles/preview", car).then(setFit, (e: Error) => setFit(e.message));
  }, [JSON.stringify(car), L]);
  return (
    <View style={{ gap: 8 }}>
      <Field label="VIN (dashboard, door frame or registration card)" value={vin} autoCapitalize="characters" testID="car-vin"
        onChangeText={(t) => { setVin(t.toUpperCase()); if (t.trim().length === 17) lookUp(t); }} />
      <Row style={{ flexWrap: "wrap", gap: 6, justifyContent: "flex-start" }}>
        {SAMPLES.map(([label, y, prefix, plant]) => <Button key={prefix} kind="ghost" label={label + " (test)"} testID={"sample-" + prefix}
          onPress={() => lookUp(sampleVin(y, prefix, plant), "TEST" + (100 + Math.floor(Math.random() * 900)))} />)}
      </Row>
      {!look ? <Muted small>Enter the VIN and we fill in the make, model, year, body, doors, seats and fuel.</Muted> : null}
      {blocked ? <Banner kind="warn">{typeof look === "string" ? look : L?.note ?? ""}</Banner> : null}
      {L && !blocked ? (
        <View style={{ gap: 8 }}>
          {L.found ? (
            <Banner kind="ok">{`${f.model_year} ${cap(f.make)} ${f.model}${L.trim ? " " + L.trim : ""} · ${[L.body && (L.body === "SUV" ? "SUV" : cap(L.body)), L.doors && L.doors + " doors",
              L.passenger_seats && L.passenger_seats + " passenger seats", L.fuel && FUEL[L.fuel]].filter(Boolean).join(" · ")}\n${SOURCE[L.source ?? ""] ?? ""}. These come from the VIN and can't be changed.`}</Banner>
          ) : <Muted small>{L.note ?? "Choose the car's details."}</Muted>}
          {locked.has("make") ? null : <Choices label="Make" value={f.make} onChange={set("make")} options={opts(MAKES)} />}
          {locked.has("model") ? null : <Field label="Model" value={f.model} onChangeText={set("model")} />}
          {locked.has("model_year") ? null : <Choices label="Model year" value={f.model_year} onChange={set("model_year")} options={opts(Array.from({ length: 14 }, (_, i) => year + 1 - i))} />}
          {locked.has("body") ? null : <Choices label="Body" value={f.body} onChange={set("body")} options={opts(BODIES)} />}
          {locked.has("passenger_seats") ? null : <Choices label="Passenger seats (not the driver)" value={f.passenger_seats} onChange={set("passenger_seats")}
            options={opts(L.seat_choices.length ? L.seat_choices : [2, 3, 4, 5, 6, 7, 8])} />}
          {locked.has("doors") ? null : <Choices label="Doors" value={f.doors} onChange={set("doors")} options={opts([2, 3, 4, 5])} />}
          {locked.has("fuel") ? null : <Choices label="Fuel" value={f.fuel} onChange={set("fuel")} options={opts(Object.keys(FUEL), (v) => FUEL[v])} />}
          <Field label="License plate (Texas)" value={f.plate} onChangeText={set("plate")} autoCapitalize="characters" testID="car-plate" />
          <Choices label="County where it's registered" value={f.county} onChange={set("county")} options={opts(["HARRIS", "FORT BEND", "MONTGOMERY", "BRAZORIA", "GALVESTON", "OTHER"])} />
          <Choices label="Outside color" value={f.exterior_color} onChange={set("exterior_color")} options={opts(COLOURS)} />
          <Choices label="Inside color" value={f.interior_color} onChange={set("interior_color")} options={opts(COLOURS)} />
          <Choices label="Seats" value={f.interior} onChange={set("interior")} options={[["CLOTH", "Cloth"], ["LEATHER", "Leather"], ["VEGAN_LEATHER", "Vegan leather"]]} />
          {typeof fit === "string" ? <Banner kind="warn">{fit}</Banner> : fit ? (
            <View style={{ gap: 4 }}>
              {fit.classes.length ? <Banner kind="ok">{"Fits: " + fit.classes.map((k) => CLASS_LABEL[k]).join(", ") + " · Service: " + fit.tiers.map((t) => TIER[t]).join(", ")}</Banner> : null}
              {fit.not_eligible.map((t) => <Banner key={t} kind="warn">{"Not eligible: " + t}</Banner>)}
              {fit.upgrades.slice(0, 3).map((u) => <Muted key={u} small>{u}</Muted>)}
            </View>
          ) : null}
          <Muted small>Test mode: sample photos, registration for a year, insurance for six months.</Muted>
          <Button label="Send for review" testID="send-car" onPress={act(async () => {
            await api.post("/vehicles", { ...car, registration_until: inDays(300), insurance_until: inDays(180), emissions_until: inDays(300), photos: "VALID_TEST_PHOTOS" },
              { action: "vehicle-add:" + vin });
            onDone();
          }, "Sent. The co-op team checks the photos and measures the trunk.")} />
        </View>
      ) : null}
    </View>
  );
}

export function CarsCard() {
  const { api } = useApp();
  const { data: cars, error } = useLoad(() => api.get<Vehicle[]>("/vehicles"));
  const [adding, setAdding] = useState(false);
  if (error) return <Banner kind="warn">{error}</Banner>;
  if (!cars) return null;
  return (
    <Card>
      <Row><H2>Your cars</H2><Muted small>{cars.length + " of 5"}</Muted></Row>
      {!cars.some((v) => v.active) ? <Banner kind="warn">No car to drive yet. Add one, or choose an approved car.</Banner> : null}
      {cars.map((v) => <CarRow key={v.id} v={v} />)}
      {cars.length < 5 ? (adding ? <AddCar onDone={() => setAdding(false)} /> : <Button kind="ghost" label="Add a car" testID="add-car" onPress={() => setAdding(true)} />) : null}
      <Muted small>Every year: registration, emissions test in Houston-area counties, insurance and a RideGuru car review with photos. Check it's clean each day you drive.</Muted>
    </Card>
  );
}

// A rider can tell the co-op about the car for 48 hours after the ride.
export function CarReport({ r }: { r: Ride }) {
  const { api } = useApp();
  const act = useAct();
  const [open, setOpen] = useState(false);
  const end = Date.parse((r as { completed_at?: string }).completed_at ?? r.pickup_at);
  if (r.status !== "COMPLETED" || Date.now() - end > 48 * 3600000) return null;
  if (!open) return <Button kind="ghost" label="Report the car" onPress={() => setOpen(true)} />;
  const issues: [string, string][] = [["NOT_CLEAN", "Not clean"], ["ODOR", "Bad smell"], ["SMOKE", "Smoke"], ["DAMAGE", "Damaged"], ["DIFFERENT_CAR", "Not the listed car"]];
  return (
    <Row style={{ flexWrap: "wrap", gap: 6, justifyContent: "flex-start" }}>
      {issues.map(([k, t]) => <Button key={k} kind="ghost" label={t} onPress={act(() => api.post("/requests/{id}/car-report", { issue: k }, { id: r.id, action: "car-report:" + r.id }),
        "Thanks. The co-op team checks the car before its next ride.")} />)}
    </Row>
  );
}
