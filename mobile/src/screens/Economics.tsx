// SPDX-License-Identifier: AGPL-3.0-only
// Driver economics: empty miles and net before offering (DRV-03), earnings rate (FIN-03).
import React, { useState } from "react";
import { TextInput, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { count, money } from "../format";
import { tr } from "../i18n";
import { C, Card, H2, Muted, Row, Text, s } from "../ui";

type Invitation = components["schemas"]["Invitation"];
const PREF = "rg.mobile.carcost";
let memory = 30;

/** The driver's car cost per mile in cents: their setting, 30 until they change it. */
export function carCost(): number {
  try {
    const v = Number(globalThis.localStorage?.getItem(PREF));
    if (Number.isFinite(v) && v > 0 && v < 500) return v;
  } catch {
    /* memory only */
  }
  return memory;
}
function setCarCost(v: number) {
  memory = v;
  try { globalThis.localStorage?.setItem(PREF, String(v)); } catch { /* memory only */ }
}

export function NetBox({ i }: { i: Invitation }) {
  if (i.suggested_fare_cents === undefined) return null;
  const extra = (i as Invitation & { stop_extra_miles10?: number }).stop_extra_miles10 ?? 0;
  const empty = i.approach ? i.approach.miles10 / 10 : null;
  const miles = ((i.distance_miles10 ?? 0) + extra) / 10 + (empty ?? 0);
  const costs = Math.round(miles * carCost());
  return (
    <View testID="net-box" style={{ gap: 2, backgroundColor: C.surface2, borderWidth: 1, borderColor: "#222d44", borderRadius: 10, padding: 10 }}>
      <Text style={{ color: C.ink }}>{empty !== null && i.approach
        ? `Empty drive to pickup: about ${empty.toFixed(1)} mi from ${i.approach.from_area} (your previous drop-off)`
        : "Empty drive to pickup: depends on where you are when you set off"}</Text>
      <Text style={{ color: C.ink, fontWeight: "700" }}>{`Estimated net at the suggested fare: ${money(i.suggested_fare_cents - costs)}`}</Text>
      <Muted small>{`${money(costs)} car costs for ${miles.toFixed(1)} mi at ${carCost()}¢/mi (your setting in Earnings)`}</Muted>
    </View>
  );
}

export function EarningsRate({ trips }: { trips: Ride[] }) {
  const [cost, setCost] = useState(String(carCost()));
  const recent = trips.filter((t) => Date.now() - Date.parse(t.completed_at ?? t.pickup_at) < 30 * 86400000);
  const minutes = recent.reduce((sum, t) => sum + (t.duration_min ?? 0), 0);
  const earned = recent.reduce((sum, t) => sum + (t.locked_pricing?.driver_payout_cents ?? 0), 0);
  const hourly = minutes ? Math.round((earned * 60) / minutes) : 0;
  return (
    <Card>
      <H2>Your earnings rate</H2>
      {minutes
        ? <Text testID="earnings-rate" style={{ color: C.ink }}>{`${money(hourly)} per hour of trip time, last 30 days (${count(recent.length, "trip")}, ${Math.round(minutes)} min)`}</Text>
        : <Muted small>Shows after your first completed trip.</Muted>}
      <Muted small>Trip time only: waiting and empty driving aren't counted yet, so your real hourly rate is lower.</Muted>
      <Row>
        <Text style={{ color: C.ink }}>Car cost per mile (¢)</Text>
        <TextInput accessibilityLabel={tr("Car cost per mile (cents)")} keyboardType="number-pad" value={cost} style={[s.input, { width: 90 }]}
          onChangeText={(t) => { setCost(t); const v = Math.round(Number(t)); if (v > 0 && v < 500) setCarCost(v); }} />
      </Row>
      <Muted small>Used for net estimates on invitations: fuel, maintenance, insurance and wear.</Muted>
    </Card>
  );
}
