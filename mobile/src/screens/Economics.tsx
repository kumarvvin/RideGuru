// SPDX-License-Identifier: AGPL-3.0-only
// Driver economics: empty miles and net before offering (DRV-03), earnings rate (FIN-03).
import React, { useState } from "react";
import { Share, TextInput, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { count, money } from "../format";
import { tr } from "../i18n";
import { useApp, useLoad } from "../app-context";
import { Button, C, Card, Choices, H2, Muted, Row, Text, s } from "../ui";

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

// The in-app fee as the server works it out: 5% of fare + trip insurance + airport fee, rounded up (web: appFee).
const PASS_THROUGH: Record<string, number> = { IAH: 300, HOU: 275 };
export function appFee(i: Invitation, fare: number): number {
  return i.collection === "IN_APP" ? Math.ceil(((fare + (PASS_THROUGH[i.airport ?? ""] ?? 0) + 300) * 5) / 100) : 0;
}

/** True net = fare − car costs (trip and empty miles) − in-app fee, with a rough $/hour. Follows a typed price. */
export function NetBox({ i, fare }: { i: Invitation; fare?: number }) {
  if (i.suggested_fare_cents === undefined) return null;
  const extra = (i as Invitation & { stop_extra_miles10?: number }).stop_extra_miles10 ?? 0;
  const empty = i.approach ? i.approach.miles10 / 10 : null;
  const miles = ((i.distance_miles10 ?? 0) + extra) / 10 + (empty ?? 0);
  const costs = Math.round(miles * carCost());
  const custom = fare !== undefined && fare > 0;
  const price = custom ? fare : i.suggested_fare_cents;
  const fee = appFee(i, price);
  const net = price - costs - fee;
  const minutes = (i.duration_min ?? 0) + Math.round((empty ?? 0) * 2);
  return (
    <View testID="net-box" style={{ gap: 4, backgroundColor: "rgba(16,185,129,0.06)", borderWidth: 1, borderColor: "rgba(16,185,129,0.28)", borderRadius: 14, padding: 12 }}>
      <Text style={{ color: C.ink }}>{empty !== null && i.approach
        ? `Empty drive to pickup: about ${empty.toFixed(1)} mi from ${i.approach.from_area} (your previous drop-off)`
        : "Empty drive to pickup: depends on where you are when you set off"}</Text>
      <Row style={{ justifyContent: "space-between", alignItems: "flex-end" }}>
        <View>
          <Text style={{ color: C.ink, fontSize: 13 }}>{custom ? "True net at your price" : "True net at the suggested fare"}</Text>
          <Text testID="net-value" style={{ color: net < 0 ? C.danger : C.emeraldText, fontWeight: "800", fontSize: 24, fontVariant: ["tabular-nums"] }}>{money(net)}</Text>
        </View>
        {minutes ? <Text style={{ color: "#6ee7b7", fontWeight: "700", fontSize: 13, fontVariant: ["tabular-nums"] }}>{`about ${money(Math.round((net * 60) / minutes))} per hour`}</Text> : null}
      </Row>
      <Muted small>{`${money(price)} fare − ${money(costs)} car costs for ${miles.toFixed(1)} mi at ${carCost()}¢/mi (your setting in Earnings)` +
        (fee ? ` − ${money(fee)} in-app fee` : "")}</Muted>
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

// Phase C: earnings statement by period (web: statementCard), car costs from the setting above.
type Statement = components["schemas"]["DriverStatement"];
type Period = Statement["period"];
const PERIODS: [Period, string][] = [["week", "7 days"], ["month", "30 days"], ["quarter", "90 days"], ["year", "This year"], ["last-year", "Last year"]];

export const csvCell = (v: string) => `"${(/^[=+\-@\t\r]/.test(v) ? "'" + v : v).replace(/"/g, '""')}"`;
const dollars = (cents: number) => (cents / 100).toFixed(2);
/** The tax export: the same columns as the web app's download. */
export function statementCsv(st: Statement, perMile: number): string {
  const car = (miles10: number) => Math.round((miles10 / 10) * perMile);
  const rows = [["Date", "From", "To", "Paid", "Payment", "Fare", "Tip", "Card fee", "Miles", `Car cost at ${perMile} cents/mi`, "Net"],
    ...[...st.rows].reverse().map((r) => [r.date, r.from_area, r.to_area, r.collection === "DIRECT" ? "Direct" : "In app", (r.payment_status === "PAID" ? "Paid" : r.payment_status === "REFUNDED" ? "Refunded" : "Waiting"), dollars(r.fare_cents),
      dollars(r.tip_cents), dollars(r.card_fee_cents), (r.miles10 / 10).toFixed(1), dollars(car(r.miles10)),
      r.payment_status === "PAID" ? dollars(r.fare_cents + r.tip_cents - r.card_fee_cents - car(r.miles10)) : ""]),
    ["Total paid", "", "", "", "", dollars(st.fares_cents), dollars(st.tips_cents), dollars(st.card_fees_cents), (st.miles10 / 10).toFixed(1), dollars(car(st.miles10)), ""],
    ["Waiting for payment (not counted)", "", "", "", "", dollars(st.receivable_cents), "", "", "", "", ""],
    ["RideGuru subscription", "", "", "", "", "", "", dollars(st.dues_cents), "", "", ""]];
  return rows.map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

export function StatementCard() {
  const { api } = useApp();
  const [period, setPeriod] = useState<Period>("week");
  const { data: st } = useLoad(() => api.get<Statement>("/driver/statement/{id}", period), [period]);
  const perMile = carCost();
  const carCosts = st ? Math.round((st.miles10 / 10) * perMile) : 0;
  const net = st ? st.net_before_car_costs_cents - carCosts : 0;
  const signed = (c: number) => (c < 0 ? "−" : "") + money(Math.abs(c));
  const line = (label: string, cents: number) => (
    <Row key={label}><Text style={{ color: C.ink }}>{label}</Text><Text style={{ color: C.ink, fontWeight: "700" }}>{signed(cents)}</Text></Row>
  );
  return (
    <Card>
      <H2>Earnings statement</H2>
      <Choices value={period} options={PERIODS} onChange={setPeriod} label="Statement period" />
      {!st ? <Muted small>Loading…</Muted> : !st.trips ? <Muted small>No completed trips in this period.</Muted> : (
        <View style={{ gap: 6 }}>
          <Muted small>{`${st.from} – ${st.to}`}</Muted>
          {line(tr("Fares"), st.fares_cents)}
          {line(tr("Tips"), st.tips_cents)}
          {line(tr("Card fees"), -st.card_fees_cents)}
          {line(tr("RideGuru subscription"), -st.dues_cents)}
          {st.receivable_cents ? <Muted small testID="receivable">{`${tr("Waiting for payment (not counted) · ")}${count(st.pending_trips, "ride")}: ${money(st.receivable_cents)}`}</Muted> : null}
          {line(`${tr("Car costs")} (${(st.miles10 / 10).toFixed(1)} mi × ${perMile}¢)`, -carCosts)}
          <Row><Text style={{ color: C.ink, fontWeight: "800" }}>True net</Text>
            <Text testID="true-net" style={{ color: C.ink, fontWeight: "800", fontSize: 20 }}>{signed(net)}</Text></Row>
          {st.direct_rides ? <Muted small>{`${tr("Direct pay saved you ")}${money(st.direct_pay_saved_cents)}${tr(" in card fees on ")}${count(st.direct_rides, "ride")}${tr(". Owed to the co-op for those rides: ")}${money(st.owed_to_coop_cents)}.`}</Muted> : null}
          <Button kind="ghost" label="Download for taxes (CSV)" onPress={() => { void Share.share({ title: "RideGuru earnings", message: statementCsv(st, perMile) }); }} />
          <Muted small>Trip miles only: miles driving to pickups aren't counted yet. Not tax advice: check the current IRS mileage rate and ask a tax preparer.</Muted>
        </View>
      )}
    </Card>
  );
}
