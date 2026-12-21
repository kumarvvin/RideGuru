// SPDX-License-Identifier: AGPL-3.0-only
// Tipping the driver (issue #88). Add, change or remove it while the driver is assigned
// or driving; after the ride, one tip within 24 hours. All of it goes to the driver: an
// in-app tip adds a small card cost so they aren't short. Same rules as the web app.
import React, { useState } from "react";
import { View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useAct, useApp } from "../app-context";
import { money } from "../format";
import { Banner, Button, Field, H2, Muted, Row, Text, C } from "../ui";

type Tip = components["schemas"]["Tip"];
const TIP_WINDOW_MS = 24 * 3600 * 1000;

export function tipOpen(r: Ride) {
  if (r.status === "ASSIGNED" || r.status === "IN_PROGRESS") return true;
  return r.status === "COMPLETED" && !r.tip && !!r.completed_at && Date.now() - new Date(r.completed_at).getTime() < TIP_WINDOW_MS;
}

export const tipSaid = (t: Tip) => "You tipped " + money(t.amount_cents) + (t.method === "DIRECT" ? ". Give it to your driver with the fare."
  : t.card_cost_cents ? " + " + money(t.card_cost_cents) + " card cost. Your driver gets all of it." : ". Your driver gets all of it.");

/** Rider: tip presets (15, 20, 25% of the fare, whole dollars) or another amount. */
export function RiderTip({ r }: { r: Ride }) {
  const { api } = useApp();
  const act = useAct();
  const [other, setOther] = useState("");
  const t = r.tip;
  const total = r.locked_pricing?.total_cents;
  if (t && r.status === "COMPLETED") return <Banner kind="ok">{tipSaid(t)}</Banner>;
  if (!total || !tipOpen(r)) return null;
  const send = (cents: number) => act(() => api.post("/requests/{id}/tip", { amount_cents: cents, expected_version: r.version },
    { id: r.id, action: "tip:" + r.id + ":" + r.version }), cents ? "Thank you! Your driver gets all of it." : "Tip removed.");
  const presets = [...new Set([15, 20, 25].map((pc) => Math.max(100, Math.round((total * pc) / 10000) * 100)))];
  const dollars = Number(other);
  const valid = Number.isInteger(dollars) && dollars >= 1 && dollars <= 200;
  return (
    <View style={{ gap: 6 }} testID={"tip-" + r.id}>
      <H2>Tip your driver</H2>
      {t ? <Text style={{ color: C.ink }}>{tipSaid(t)}</Text>
        : <Muted small>{r.status === "COMPLETED" ? "Add a tip within 24 hours of your ride." : "You can change or remove it until the ride ends."}</Muted>}
      <Row style={{ gap: 6, flexWrap: "wrap" }}>
        {presets.map((c) => (
          <View key={c} style={{ flexGrow: 1 }}>
            <Button testID={`tip-${c}`} kind={t?.amount_cents === c ? "accent" : "ghost"} label={money(c)} onPress={send(c)} />
          </View>
        ))}
      </Row>
      <Row style={{ gap: 6, alignItems: "flex-end" }}>
        <View style={{ flex: 1 }}>
          <Field label="Other tip amount in dollars" keyboardType="number-pad" value={other} onChangeText={setOther} testID="tip-other" />
        </View>
        <Button testID="tip-other-send" kind="ghost" label="Tip" disabled={!valid} onPress={send(dollars * 100)} />
      </Row>
      {t && r.status !== "COMPLETED" ? <Button testID="tip-remove" kind="ghost" label="Remove tip" onPress={send(0)} /> : null}
    </View>
  );
}

/** Driver: a tip from the rider, all theirs. */
export function DriverTip({ r }: { r: Ride }) {
  const t = r.tip;
  if (!t?.amount_cents) return null;
  return <Banner kind="ok">{"Tip from the rider: " + money(t.amount_cents) + (t.method === "DIRECT" ? ". The rider gives it to you directly."
    : t.status === "PLANNED" ? ". Paid with the fare; all of it is yours." : ". All of it is yours.")}</Banner>;
}
