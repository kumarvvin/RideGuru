// SPDX-License-Identifier: AGPL-3.0-only
// #95: waiting and tolls, itemised and passed to the driver at cost. Tolls need the rider's yes.
import React, { useState } from "react";
import { View } from "react-native";
import type { Ride } from "../api/client";
import { useApp } from "../app-context";
import { money } from "../format";
import { Banner, Button, Field, Muted, Row } from "../ui";

export function extrasLines(r: Ride): [string, number][] {
  const x = r.extras;
  if (!x?.settled) return [];
  const rows: [string, number][] = [];
  if (x.waiting?.cents) rows.push([`Waiting, ${x.waiting.charged_minutes} min after ${x.waiting.free_minutes} free (to your driver)`, x.waiting.cents]);
  if (x.tolls?.status === "APPROVED") rows.push(["Tolls, at cost (to your driver)", x.tolls.cents]);
  if (x.card_cost_cents) rows.push(["Card cost on waiting and tolls", x.card_cost_cents]);
  return rows;
}

export const extraTotal = (r: Ride) => (r.extras?.settled ? r.extras.total_cents ?? 0 : 0);

const STATUS: Record<string, string> = { PROPOSED: "waiting for the rider", APPROVED: "approved", DECLINED: "declined by the rider" };

export function TollsBox({ r, driver }: { r: Ride; driver: boolean }) {
  const { api, toast, refresh } = useApp();
  const [open, setOpen] = useState(false);
  const [dollars, setDollars] = useState("");
  const t = r.extras?.tolls;
  if (r.status !== "IN_PROGRESS") return null;
  const run = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done); setOpen(false); } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  if (driver) {
    return (
      <View style={{ gap: 6 }}>
        {t ? <Muted small>{`Tolls ${money(t.cents)}: ${STATUS[t.status] ?? t.status.toLowerCase()}`}</Muted> : null}
        {t?.status === "APPROVED" ? null : !open ? <Button kind="ghost" testID={"tolls-" + r.id} label="Paid a toll on this ride?" onPress={() => setOpen(true)} /> : (
          <View style={{ gap: 6 }}>
            <Field label="Tolls paid ($)" value={dollars} onChangeText={setDollars} keyboardType="decimal-pad" placeholder="0.00" />
            <Button label="Send to rider" onPress={() => run(() => api.post("/requests/{id}/tolls",
              { expected_version: r.version, amount_cents: Math.round(Number(dollars) * 100) }, { id: r.id, action: "tolls:" + r.id + ":" + r.version }),
              "Sent. The rider approves before it's charged.")} />
          </View>
        )}
      </View>
    );
  }
  if (!t) return null;
  if (t.status !== "PROPOSED") return <Muted small>{`Tolls ${money(t.cents)} ${t.status.toLowerCase()}`}</Muted>;
  const answer = (accept: boolean) => run(() => api.post("/requests/{id}/tolls/answer", { expected_version: r.version, accept },
    { id: r.id, action: "tolls-answer:" + r.id + ":" + r.version }), accept ? "Tolls approved. They're added at cost." : "Tolls declined. You won't be charged for them.");
  return (
    <Banner kind="warn">
      {`Your driver paid ${money(t.cents)} in tolls on this ride. Add them at cost?`}
      <Row style={{ gap: 8, marginTop: 8 }}>
        <Button label="Approve tolls" testID={"approve-tolls-" + r.id} onPress={() => answer(true)} />
        <Button kind="ghost" label="Decline" onPress={() => answer(false)} />
      </Row>
    </Banner>
  );
}
