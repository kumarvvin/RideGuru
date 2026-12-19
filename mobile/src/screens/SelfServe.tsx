// SPDX-License-Identifier: AGPL-3.0-only
// Rider self-serve: move the pickup time, and see an itemized receipt.
import React, { useState } from "react";
import { Pressable, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";

type Pricing = components["schemas"]["Pricing"];
import { useApp } from "../app-context";
import { money, niceName, routeText, when } from "../format";
import { tr } from "../i18n";
import { Button, C, Muted, Row, Sheet, Text } from "../ui";
import { TimePicker } from "./Book";

type R = Ride & { safety_review_required?: boolean; pickup_identity?: { vehicle_class: string } };

export function canReschedule(r: R) {
  return (r.status === "ASSIGNED" && (!r.driver_stage || r.driver_stage === "ASSIGNED") && !r.pickup_change_pending &&
    !r.safety_review_required) || ["REQUESTED", "RECOVERY_PENDING"].includes(r.status);
}

/** "Change pickup time": an assigned driver must confirm the new time. */
export function RescheduleBox({ r }: { r: R }) {
  const { api, toast, refresh } = useApp();
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(new Date(r.pickup_at));
  if (!canReschedule(r)) return null;
  const save = async () => {
    if (at.getTime() <= Date.now()) return toast("Choose a pickup time in the future.", true);
    try {
      await api.post("/requests/{id}/pickup", { expected_version: r.version, observed_at: new Date().toISOString(), ready_at: at.toISOString() },
        { id: r.id, action: "pickup:" + r.id + ":" + at.toISOString() });
      toast(r.status === "ASSIGNED" ? "Pickup moved. Your driver is asked to confirm the new time." : "Pickup moved. Drivers see the new time.");
      setOpen(false);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      refresh();
    }
  };
  return (
    <View style={{ gap: 8, borderWidth: 1, borderColor: C.line, borderRadius: 12, padding: 12 }}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} accessibilityLabel={tr("Change pickup time")}
        onPress={() => setOpen(!open)} style={{ minHeight: 32, justifyContent: "center" }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>Change pickup time</Text>
      </Pressable>
      {open ? (
        <>
          <TimePicker label="New pickup time" value={at} onChange={setAt} />
          {r.status === "ASSIGNED" ? <Muted small>Your driver must confirm the new time. If they can't make it, we find another driver at the same price.</Muted> : null}
          <Button label="Save new time" onPress={save} />
        </>
      ) : null}
    </View>
  );
}

export function receiptLines(p: Pricing): [string, number][] {
  const lines: [string, number][] = [];
  if (p.suggested_fare_cents !== undefined && p.driver_raise_cents) {
    lines.push(["Suggested fare", p.suggested_fare_cents], [p.driver_raise_cents > 0 ? "Driver's raise" : "Driver's discount", p.driver_raise_cents]);
  } else lines.push(["Driver's fare", p.driver_payout_cents]);
  if (p.insurance_cents) lines.push(["Trip insurance (passed through)", p.insurance_cents]);
  if (p.external_fee_cents) lines.push(["Airport fee (passed through)", p.external_fee_cents]);
  lines.push(["Card processing (passed through)", p.estimated_processing_cents ?? 0]);
  if (p.operating_fee_cents) lines.push(["Platform fee", p.operating_fee_cents]);
  if (p.tax_cents) lines.push(["Tax", p.tax_cents]);
  return lines;
}

/** "Receipt" link for a completed ride. */
export function ReceiptButton({ r }: { r: R }) {
  const [open, setOpen] = useState(false);
  const p = r.locked_pricing;
  if (!p) return null;
  const line = (label: string, cents: number, bold = false) => (
    <Row key={label} style={{ justifyContent: "space-between", borderBottomWidth: bold ? 0 : 1, borderColor: C.line, paddingVertical: 6 }}>
      <Text style={{ color: C.ink, fontWeight: bold ? "800" : "400", flexShrink: 1 }}>{label}</Text>
      <Text style={{ color: C.ink, fontWeight: bold ? "800" : "400" }}>{(cents < 0 ? "−" : "") + money(Math.abs(cents))}</Text>
    </Row>
  );
  return (
    <>
      <Button kind="ghost" label="Receipt" onPress={() => setOpen(true)} />
      <Sheet title="Receipt" visible={open} onClose={() => setOpen(false)}>
        <View testID="receipt" style={{ gap: 4 }}>
          <Text style={{ fontWeight: "700", color: C.ink }}>{routeText(r)}</Text>
          <Muted small>{"Pickup " + when(r.pickup_at) + (r.completed_at ? " · completed " + when(r.completed_at) : "")}</Muted>
          <Muted small>{"Driver: " + niceName(r.driver) + (r.distance_miles10 ? " · " + (r.distance_miles10 / 10).toFixed(1) + " mi" : "")}</Muted>
          {receiptLines(p).map(([label, cents]) => line(label, cents))}
          {line("Total", p.total_cents, true)}
          <Muted small>The driver keeps the whole fare. RideGuru takes no commission. Test mode: no real card was charged.</Muted>
        </View>
      </Sheet>
    </>
  );
}
