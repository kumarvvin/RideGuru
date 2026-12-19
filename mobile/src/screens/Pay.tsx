// SPDX-License-Identifier: AGPL-3.0-only
// Paying for a ride: in the app (the app keeps 5% for card costs) or straight to the driver (cash, Zelle...).
// Drivers choose bookings only, bookings with payment, or either. Riders choose too; the price is the same.
import React, { useState } from "react";
import { View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useAct, useApp, useLoad } from "../app-context";
import { count, money } from "../format";
import { Banner, Button, C, Card, Chip, H2, MultiChoices, Muted, Row, Segmented, Text } from "../ui";

type Settings = components["schemas"]["PaymentSettings"];
type Collections = components["schemas"]["Collections"];
export type PayWith = "EITHER" | "IN_APP" | "DIRECT";
type P = { collection?: string; total_cents: number; driver_payout_cents: number; owed_to_coop_cents?: number; app_fee_percent?: number };

export const PAY_METHODS: [string, string][] = [["CASH", "Cash"], ["ZELLE", "Zelle"], ["VENMO", "Venmo"], ["CASH_APP", "Cash App"], ["OTHER", "Other"]];
export const payName = (m?: string) => (PAY_METHODS.find((x) => x[0] === m) ?? [m, m ?? ""])[1];
export function payLine(p?: { collection?: string }, methods?: string[]) {
  if (!p?.collection) return null;
  return p.collection === "DIRECT"
    ? "Pay the driver directly" + (methods?.length ? ": " + methods.map(payName).join(", ") : "")
    : "Pay in the app";
}
const priced = (r: Ride) => r.locked_pricing as (P & Ride["locked_pricing"]) | undefined;
const active = (r: Ride) => r.status === "IN_PROGRESS" || r.status === "COMPLETED";

/** Rider, when booking: how they'll pay. */
export function PayChoice({ value, onChange }: { value: PayWith; onChange: (v: PayWith) => void }) {
  return (
    <View style={{ gap: 6 }}>
      <Segmented label="How you'll pay" value={value} onChange={onChange}
        options={[["EITHER", "Either"], ["IN_APP", "In the app"], ["DIRECT", "Pay the driver"]]} />
      <Muted small>{value === "DIRECT" ? "Pay your driver directly when you get in or out: cash, Zelle, Venmo or Cash App. Same price."
        : value === "IN_APP" ? "Pay in the app when your driver asks. Same price." : "Either way, same price. Your driver's offer shows which."}</Muted>
    </View>
  );
}

/** Rider, during and after the ride. */
export function RiderPay({ r }: { r: Ride }) {
  const { api } = useApp();
  const act = useAct();
  const p = priced(r);
  if (!p?.collection || !active(r)) return null;
  if (p.collection === "DIRECT") {
    return r.collection_status === "COLLECTED"
      ? <Banner kind="ok">{`Your driver confirmed payment: ${payName(r.collected_method)}.`}</Banner>
      : <Banner>{`Pay your driver ${money(p.total_cents)} directly (cash or their app).`}</Banner>;
  }
  if (r.collection_status === "PAID") return <Banner kind="ok">{`Paid in the app: ${money(p.total_cents)}.`}</Banner>;
  if (r.collection_status !== "REQUESTED") return <Muted small>{`You'll pay ${money(p.total_cents)} in the app when your driver asks.`}</Muted>;
  return (
    <View style={{ gap: 6 }}>
      <Banner>Your driver asked for payment.</Banner>
      <Button testID={"pay-" + r.id} label={"Pay " + money(p.total_cents)}
        onPress={act(() => api.post("/requests/{id}/pay", {}, { id: r.id, action: "pay:" + r.id }), "Paid. Thank you!")} />
    </View>
  );
}

/** Driver: collect at pickup or drop-off, or request payment in the app. */
export function DriverPay({ r, methods }: { r: Ride; methods?: string[] }) {
  const { api } = useApp();
  const act = useAct();
  const ways = methods?.length ? methods : ["CASH"];
  const [method, setMethod] = useState(ways[0]);
  const p = priced(r);
  if (!p?.collection) return null;
  if (p.collection === "DIRECT") {
    if (r.collection_status === "COLLECTED") {
      return <Banner kind="ok">{`Paid to you: ${payName(r.collected_method)} at ${r.collected_moment === "PICKUP" ? "pickup" : "drop-off"}.`}</Banner>;
    }
    const mark = (moment: "PICKUP" | "DROPOFF") => act(() => api.post("/requests/{id}/collected", { method, moment },
      { id: r.id, action: "collected:" + r.id }), "Payment recorded. The rider gets a receipt.");
    return (
      <View style={{ gap: 8 }}>
        <Banner>{`The rider pays you ${money(p.total_cents)} directly. You owe the co-op ${money(p.owed_to_coop_cents ?? 0)} (trip insurance and airport fee), added to your next subscription bill.`}</Banner>
        {active(r) ? (
          <>
            <Segmented label="Paid with" value={method} onChange={setMethod} options={PAY_METHODS.filter(([m]) => ways.includes(m))} />
            <Row>
              <View style={{ flex: 1 }}><Button kind="ghost" testID={"paid-pickup-" + r.id} label="Paid at pickup" onPress={mark("PICKUP")} /></View>
              <View style={{ flex: 1 }}><Button kind="ghost" testID={"paid-dropoff-" + r.id} label="Paid at drop-off" onPress={mark("DROPOFF")} /></View>
            </Row>
          </>
        ) : null}
      </View>
    );
  }
  const fee = `You get ${money(p.driver_payout_cents)} after the ${p.app_fee_percent ?? 5}% in-app payment fee.`;
  if (r.collection_status === "PAID") return <View style={{ gap: 4 }}><Banner kind="ok">{`Paid in the app: ${money(p.total_cents)}.`}</Banner><Muted small>{fee}</Muted></View>;
  if (r.collection_status === "REQUESTED") return <View style={{ gap: 4 }}><Banner>{`Waiting for the rider to pay ${money(p.total_cents)} in the app.`}</Banner><Muted small>{fee}</Muted></View>;
  if (!active(r)) return <Muted small>{"Paid in the app. " + fee}</Muted>;
  return (
    <View style={{ gap: 4 }}>
      <Button testID={"request-pay-" + r.id} label={"Request payment · " + money(p.total_cents)}
        onPress={act(() => api.post("/requests/{id}/request-payment", {}, { id: r.id, action: "request-payment:" + r.id }),
          "Payment requested. The rider pays in the app.")} />
      <Muted small>{fee}</Muted>
    </View>
  );
}

export function useDirectMethods(on: boolean) {
  const { api } = useApp();
  const { data } = useLoad(() => (on ? api.get<Settings>("/payment-settings") : Promise.resolve(null)), [on]);
  return data?.direct_methods;
}

/** Driver, Today: how they get paid. */
export function PaySettingsCard() {
  const { api } = useApp();
  const act = useAct();
  const { data } = useLoad(() => api.get<Settings>("/payment-settings"));
  const [draft, setDraft] = useState<{ v: number; collect: string; methods: string[] } | null>(null);
  if (!data) return null;
  const d = draft && draft.v === data.version ? draft : { v: data.version, collect: data.collect, methods: data.direct_methods };
  const changed = d.collect !== data.collect || d.methods.join() !== data.direct_methods.join();
  return (
    <Card>
      <Row style={{ justifyContent: "space-between" }}>
        <H2>How you get paid</H2>
        <Chip>{{ IN_APP: "In the app", DIRECT: "Directly", EITHER: "Either" }[data.collect] ?? data.collect}</Chip>
      </Row>
      <Segmented label="How you get paid" value={d.collect} onChange={(collect) => setDraft({ ...d, collect })}
        options={[["DIRECT", "Bookings only"], ["IN_APP", "With payment"], ["EITHER", "Either"]]} />
      <Muted small>{d.collect === "DIRECT"
        ? "Bookings only: riders pay you directly when they get in or out. You keep it all and owe the co-op the trip insurance and airport fees."
        : d.collect === "IN_APP" ? "With payment: you request payment in the app and get the fare minus a 5% card fee."
        : "Either: riders choose. Direct-pay riders pay you; in-app riders pay through the app (5% fee)."}</Muted>
      {d.collect === "IN_APP" ? null : (
        <MultiChoices label="Ways riders can pay you directly" values={d.methods} max={PAY_METHODS.length}
          options={PAY_METHODS} onChange={(methods) => setDraft({ ...d, methods })} />
      )}
      <Button testID="save-pay-settings" label="Save" disabled={!changed} onPress={act(async () => {
        await api.post("/payment-settings", { collect: d.collect, direct_methods: d.methods, expected_version: data.version },
          { action: `pay-settings:${data.version}:${d.collect}:${d.methods.join(",")}` });
        setDraft(null);
      }, "Saved. Riders see how you get paid before they accept.")} />
    </Card>
  );
}

/** Driver, Earnings: in-app versus direct. */
export function CollectionsCard() {
  const { api } = useApp();
  const { data: c } = useLoad(() => api.get<Collections>("/collections"));
  if (!c || !(c.in_app_rides || c.direct_rides)) return null;
  return (
    <Card>
      <H2>How you were paid</H2>
      {c.in_app_rides ? <Text style={{ color: C.ink }}>{`In the app: ${count(c.in_app_rides, "ride")}, you got ${money(c.in_app_payout_cents)} after ${money(c.app_fees_cents)} in card fees (${c.app_fee_percent}%).` +
        (c.unpaid_in_app_rides ? ` ${count(c.unpaid_in_app_rides, "ride")} not paid yet.` : "")}</Text> : null}
      {c.direct_rides ? <Text style={{ color: C.ink }}>{`Directly: ${count(c.direct_rides, "ride")}, ${money(c.collected_directly_cents)} collected. You owe the co-op ${money(c.owed_to_coop_cents)} for trip insurance and airport fees, added to your next subscription bill.` +
        (c.unconfirmed_direct_rides ? ` ${count(c.unconfirmed_direct_rides, "ride")} not marked paid.` : "")}</Text> : null}
    </Card>
  );
}
