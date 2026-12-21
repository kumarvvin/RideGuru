// SPDX-License-Identifier: AGPL-3.0-only
// Flight tracking for airport pickups (quick demo). Test flights use airline RG.
import React, { useState } from "react";
import { Pressable, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useAct, useApp } from "../app-context";
import { clock } from "../format";
import { Banner, Button, C, Chip, Field, Muted, Row, Segmented, Text } from "../ui";

type Lookup = components["schemas"]["FlightLookup"];
type Flight = components["schemas"]["Flight"];
export type FlightPick = { airline: string; number: string; date: string; international: boolean; found: Lookup | null; landed?: boolean };

const STATUS: Record<string, string> = { SCHEDULED: "On time", DELAYED: "Delayed", EARLY: "Early", IN_AIR: "In the air", LANDED: "Landed",
  AT_GATE: "At the gate", CANCELLED: "Cancelled", DIVERTED: "Diverted" };
const ymd = (offset: number) => new Date(Date.now() + offset * 86400000).toLocaleDateString("en-CA", { timeZone: "America/Chicago" });

export function newFlight(): FlightPick {
  return { airline: "RG", number: "", date: ymd(0), international: false, found: null };
}

export function flightField(f: FlightPick) {
  return f.found ? { flight: { airline: f.airline.trim().toUpperCase(), number: f.number.trim(), date: f.date, international: f.international } } : {};
}

/** Rider, booking an airport pickup: required; sets the pickup time from the flight. */
export function FlightBox({ value, onChange, airport, setPickup }:
  { value: FlightPick; onChange: (f: FlightPick) => void; airport: string; setPickup: (d: Date) => void }) {
  const { api } = useApp();
  const act = useAct();
  const set = (patch: Partial<FlightPick>) => onChange({ ...value, ...patch, found: null });
  const f = value.found;
  const late = f && f.estimated_arrival !== f.scheduled_arrival;
  const landedChoice = (
    <Segmented label="Your flight" value={value.landed ? "LANDED" : "FLYING"} onChange={(v) => onChange({ ...value, landed: v === "LANDED", found: null })}
      options={[["FLYING", "I'm flying in"], ["LANDED", "I've already landed"]]} />
  );
  if (value.landed) {
    return (
      <View style={{ gap: 8 }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>Your flight</Text>
        {landedChoice}
        <Muted small>No flight to track. Your driver is invited for the pickup time you choose.</Muted>
      </View>
    );
  }
  return (
    <View style={{ gap: 8 }}>
      <Text style={{ fontWeight: "700", color: C.ink }}>Your flight</Text>
      {landedChoice}
      <Muted small>We track it and move your pickup if it's late. Test flights use airline RG, like RG 106.</Muted>
      <Row>
        <View style={{ width: 90 }}><Field label="Airline" value={value.airline} onChangeText={(t) => set({ airline: t })} autoCapitalize="characters" maxLength={2} testID="flight-airline" /></View>
        <View style={{ flex: 1 }}><Field label="Flight number" value={value.number} onChangeText={(t) => set({ number: t })} keyboardType="number-pad" maxLength={4} testID="flight-number" /></View>
      </Row>
      <Segmented label="Flight date" value={value.date} onChange={(d) => set({ date: d })} options={[[ymd(0), "Today"], [ymd(1), "Tomorrow"]]} />
      <Segmented label="Flight type" value={value.international ? "INTL" : "DOM"} onChange={(v) => set({ international: v === "INTL" })}
        options={[["DOM", "Domestic"], ["INTL", "International (customs)"]]} />
      {f ? (
        <Banner kind={late ? "warn" : "ok"}>{`${f.airline} ${f.number} · ${STATUS[f.status]} · arrives ${clock(f.estimated_arrival)}` +
          (late ? ` (scheduled ${clock(f.scheduled_arrival)})` : "") + `, terminal ${f.terminal}. Pickup ${clock(f.suggested_pickup_at)}, after ${f.walk_minutes} min to walk out.`}</Banner>
      ) : (
        <Button kind="ghost" label="Look up flight" testID="flight-lookup" onPress={act(async () => {
          const found = await api.post<Lookup>("/flights/lookup", { airline: value.airline.trim().toUpperCase(), number: value.number.trim(),
            date: value.date, airport, international: value.international });
          onChange({ ...value, found });
          setPickup(new Date(found.suggested_pickup_at));
        })} />
      )}
    </View>
  );
}

export function FlightLine({ flight }: { flight?: Flight | null }) {
  if (!flight) return null;
  return (
    <Row style={{ justifyContent: "space-between" }}>
      <Text style={{ color: C.ink }}>{`${flight.airline} ${flight.number}` + (flight.tracked ? ` · arrives ${clock(flight.estimated_arrival)}` : "")}</Text>
      <Chip warn={["DELAYED", "CANCELLED", "DIVERTED"].includes(flight.status)}>{STATUS[flight.status]}</Chip>
    </Row>
  );
}

/** Gate to car: steps for the rider. Sample data in test mode, and labelled so. */
function ArrivalGuide({ guide, startOpen }: { guide?: Flight["guide"]; startOpen: boolean }) {
  const [open, setOpen] = useState(startOpen);
  if (!guide) return null;
  return (
    <View style={{ gap: 6, borderWidth: 1, borderColor: C.line, borderRadius: 12, padding: 12 }} testID="arrival-guide">
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} onPress={() => setOpen(!open)}>
        <Text style={{ fontWeight: "700", color: C.ink }}>{open ? "▾" : "▸"} Your way to the car · about {guide.walk_minutes} min</Text>
      </Pressable>
      {open ? guide.steps.map((step, i) => (
        <View key={i} style={{ flexDirection: "row", gap: 10 }}>
          <Text style={{ color: C.accent, fontWeight: "800", width: 16, fontVariant: ["tabular-nums"] }}>{i + 1}</Text>
          <Text style={{ flex: 1, color: C.ink }}>{step}</Text>
        </View>
      )) : null}
      {open && guide.sample ? <Muted small>Sample guide for test mode. Doors and zones are examples: follow the signs at the airport.</Muted> : null}
    </View>
  );
}

export function RiderFlight({ r }: { r: Ride }) {
  const { api } = useApp();
  const act = useAct();
  const [number, setNumber] = useState("");
  const fl = (r as Ride & { flight?: Flight }).flight;
  if (!fl || !fl.tracked || !["REQUESTED", "RECOVERY_PENDING", "ASSIGNED"].includes(r.status)) return null;
  const off = fl.status === "CANCELLED" || fl.status === "DIVERTED";
  return (
    <View style={{ gap: 6 }}>
      <FlightLine flight={fl} />
      {fl.moved_from ? <Banner kind="warn">{`Your flight is late, so your pickup moved from ${clock(fl.moved_from)} to ${clock(r.pickup_at)}. Your driver has been told.`}</Banner> : null}
      {fl.early_ready_at ? <Muted small>{`Landing early. Your pickup stays at ${clock(r.pickup_at)}.`}</Muted> : null}
      {off ? null : <ArrivalGuide guide={fl.guide} startOpen={r.status === "ASSIGNED"} />}
      {off ? (
        <>
          <Banner kind="warn">{`Your flight was ${STATUS[fl.status].toLowerCase()}. The ride is on hold. Give your new flight, or cancel for free.`}</Banner>
          <Field label="New flight number (RG)" value={number} onChangeText={setNumber} keyboardType="number-pad" testID={"new-flight-" + r.id} />
          <Button label="Update flight" onPress={act(() => api.post("/requests/{id}/flight-change", { expected_version: r.version,
            flight: { airline: "RG", number: number.trim(), date: fl.date, international: fl.international } },
            { id: r.id, action: "flight-change:" + r.id + ":" + number }), "Flight updated. Your pickup follows it.")} />
        </>
      ) : null}
    </View>
  );
}

export function DriverFlight({ r }: { r: Ride }) {
  const fl = (r as Ride & { flight?: Flight }).flight;
  if (!fl) return null;
  return (
    <View style={{ gap: 6 }}>
      <FlightLine flight={fl} />
      {fl.guide ? <Muted small>{"Meet at " + fl.guide.meet_at + (fl.guide.sample ? " (sample)" : "")}</Muted> : null}
      {fl.clash ? <Banner kind="warn">This flight delay clashes with your next ride. Release one of them so another driver can take it.</Banner> : null}
      {fl.early_ready_at ? <Muted small>{`Landing early: the rider may be ready about ${clock(fl.early_ready_at)}. Pickup stays at ${clock(r.pickup_at)}.`}</Muted> : null}
      {fl.status === "CANCELLED" || fl.status === "DIVERTED" ? <Banner kind="warn">{`Flight ${STATUS[fl.status].toLowerCase()}. The ride is on hold; no no-show while the rider rebooks.`}</Banner> : null}
    </View>
  );
}
