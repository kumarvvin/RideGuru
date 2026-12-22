// SPDX-License-Identifier: AGPL-3.0-only
// Driver: find a paid ride back from an airport drop-off instead of driving back empty.
import React, { useState } from "react";
import { Pressable, View } from "react-native";
import type { components } from "../api/schema";
import { useApp } from "../app-context";
import { clock, friendly, miles, money } from "../format";
import { Banner, Button, C, Card, Choices, Field, H2, Label, Muted, Row, Segmented, Text } from "../ui";
import { TimePicker } from "./Book";

type Anchor = components["schemas"]["ReturnAnchor"];
type Option = {
  kind: string; invitation_id?: string; feasible: boolean; certainty?: string; paid_miles10?: number; empty_miles10?: number;
  wait_min_range?: [number, number]; arrive_by: string; incremental_value_cents: number; projected_driver_payout_cents: number; projected_driver_fare_cents: number; app_fee_cents?: number;
};
type Plan = { decision: string; options: Option[] };

const DECISIONS: Record<string, string> = {
  CONSIDER_RETURN_OFFER: "A return ride could fit. Send an offer below.",
  LEAVE_IF_NO_MATCH: "No return ride fits right now. A longer wait or a later home-by time may find one.",
  KEEP_CONFIRMED: "You already have a confirmed ride back.",
  DEADLINE_UNREACHABLE: "You can't get home by that time. Choose a later time.",
  COMMITMENT_REVIEW: "Sort out your current booking first.",
  ROUTE_UNAVAILABLE: "We can't estimate that route right now.",
};

export function ReturnPanel({ anchor }: { anchor: Anchor }) {
  const { api, toast } = useApp();
  const completed = anchor.status === "COMPLETED";
  const arrive = new Date(anchor.estimated_airport_arrival ?? Date.now()).getTime();
  const [open, setOpen] = useState(false);
  const [destination, setDestination] = useState(anchor.origin_zone ?? anchor.destination_choices[0]);
  const [deadline, setDeadline] = useState(() => new Date(Math.ceil((arrive + 4 * 3600000) / 900000) * 900000));
  const [wait, setWait] = useState("60");
  const [fare, setFare] = useState("60");
  const [cost, setCost] = useState("30");
  const [hourly, setHourly] = useState("20");
  const [gain, setGain] = useState("5");
  // Completing the drop-off doesn't mean the driver is still at the airport: ask every time.
  const [here, setHere] = useState(false);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [sent, setSent] = useState<Record<string, boolean>>({});
  const ready = !completed || here;

  async function check() {
    try {
      if (!(Number(fare) > 0)) throw new Error("Enter the price you'd want for a ride back.");
      setPlan(await api.post<Plan>("/return-plan", {
        anchor_id: anchor.id, destination, deadline: deadline.toISOString(), max_wait_min: Number(wait),
        vehicle_cost_cents_per_mile: Math.round(Number(cost)), time_value_cents_per_hour: Math.round(Number(hourly) * 100),
        min_incremental_value_cents: Math.round(Number(gain) * 100), hypothetical_driver_fare_cents: Math.round(Number(fare) * 100),
        at_airport_if_completed: completed && here,
      }));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  if (!open) {
    return <Button kind="ghost" label={"Find a ride back from " + anchor.airport} onPress={() => setOpen(true)} />;
  }
  const empty = plan?.options.find((o) => o.kind === "LEAVE_EMPTY");
  return (
    <Card>
      <H2>Ride back from {anchor.airport}</H2>
      <Muted small>{completed ? `You dropped off at ${anchor.airport}. Confirm you're still there to look for riders going your way.`
        : `Arriving at ${anchor.airport} around ${clock(anchor.estimated_airport_arrival ?? new Date().toISOString())}. We'll look for riders going your way.`}</Muted>
      <Label>Going back to</Label>
      <Choices label="Going back to" value={destination} onChange={setDestination} options={anchor.destination_choices.map((z) => [z, z] as [string, string])} />
      <Label>Longest wait</Label>
      <Choices label="Longest wait" value={wait} onChange={setWait}
        options={["0", "30", "60", "90", "120", "180"].map((m) => [m, m === "0" ? "No waiting" : m + " min"] as [string, string])} />
      <TimePicker label="Be home by" value={deadline} onChange={setDeadline} />
      <Field label="Your price for a ride back (USD)" value={fare} onChangeText={setFare} keyboardType="decimal-pad" />
      <Row>
        <View style={{ flex: 1 }}><Field label="Car ¢/mile" value={cost} onChangeText={setCost} keyboardType="number-pad" /></View>
        <View style={{ flex: 1 }}><Field label="Your $/hour" value={hourly} onChangeText={setHourly} keyboardType="decimal-pad" /></View>
        <View style={{ flex: 1 }}><Field label="Min. gain $" value={gain} onChangeText={setGain} keyboardType="decimal-pad" /></View>
      </Row>
      {completed ? (
        <Segmented label={"Still at " + anchor.airport} value={here ? "yes" : "no"} onChange={(v) => { setHere(v === "yes"); setPlan(null); }}
          options={[["no", "Not confirmed"], ["yes", `I'm still at ${anchor.airport}`]]} />
      ) : null}
      <Button kind="ghost" label="Check return rides" disabled={!ready} onPress={check} />
      {plan ? (
        <View style={{ gap: 8 }}>
          <Banner kind={plan.decision === "CONSIDER_RETURN_OFFER" ? "ok" : "info"}>{DECISIONS[plan.decision] ?? friendly(plan.decision)}</Banner>
          {empty?.empty_miles10 ? <Muted small>Driving back empty: about {miles(empty.empty_miles10)}, home by {clock(empty.arrive_by)}.</Muted> : null}
          {plan.options.filter((o) => o.invitation_id && o.feasible).map((o) => {
            const done = sent[o.invitation_id!] || o.certainty === "OWN_OFFER_PENDING";
            return (
              <View key={o.invitation_id} style={{ borderWidth: 1, borderColor: C.line, borderRadius: 12, padding: 12, gap: 6 }}>
                <Text style={{ fontWeight: "700", color: C.ink }}>{o.kind === "PARTIAL_RETURN" ? "Part of the way" : "All the way"} · {miles(o.paid_miles10 ?? 0)} paid</Text>
                <Muted small>{[o.wait_min_range ? `${o.wait_min_range[0]}–${o.wait_min_range[1]} min wait` : "", "home by " + clock(o.arrive_by)].filter(Boolean).join(" · ")}</Muted>
                {o.incremental_value_cents > 0 ? <Text style={{ color: C.ok, fontWeight: "600" }}>About {money(o.incremental_value_cents)} better than driving back empty</Text> : null}
                {done ? <Banner kind="ok">Offer sent</Banner> : (
                  <Button label={"Offer " + money(o.projected_driver_fare_cents) + (o.app_fee_cents ? " · you get " + money(o.projected_driver_payout_cents) : "")} onPress={async () => {
                    try {
                      await api.post("/invitations/{id}/bid", { driver_fare_cents: o.projected_driver_fare_cents },
                        { id: o.invitation_id, action: "bid:" + o.invitation_id });
                      setSent({ ...sent, [o.invitation_id!]: true });
                      toast("Offer sent. The rider decides.");
                    } catch (e) {
                      toast((e as Error).message, true);
                    }
                  }} />
                )}
              </View>
            );
          })}
        </View>
      ) : null}
      <Muted small>Estimates only. A return ride isn't booked until a rider accepts your offer.</Muted>
      <Pressable accessibilityRole="button" accessibilityLabel="Hide ride back" onPress={() => setOpen(false)}><Text style={{ color: C.info, fontWeight: "700" }}>Hide</Text></Pressable>
    </Card>
  );
}
