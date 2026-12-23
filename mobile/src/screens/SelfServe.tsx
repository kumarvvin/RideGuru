// SPDX-License-Identifier: AGPL-3.0-only
// Rider self-serve: move the pickup time, and see an itemized receipt.
import { extrasLines } from "./Extras";
import React, { useState } from "react";
import { Pressable, Share, View } from "react-native";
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

/** Signed in: book a completed trip again (same places, car and comfort) at a new time. Drivers send fresh offers. */
export function RideAgainBox({ r, onBooked }: { r: R; onBooked?: () => void }) {
  const { api, toast, refresh } = useApp();
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(() => {
    const d = new Date(Date.now() + 86400000);
    const src = new Date(r.pickup_at);
    d.setHours(src.getHours(), src.getMinutes(), 0, 0);
    return d;
  });
  const book = async () => {
    if (at.getTime() <= Date.now()) return toast("Choose a pickup time in the future.", true);
    try {
      await api.post("/requests/{id}/repeat", { pickup_at: at.toISOString() }, { id: r.id, action: "repeat:" + r.id + ":" + at.toISOString() });
      toast("Ride requested. Offers will appear in Trips.");
      setOpen(false);
      onBooked?.();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      refresh();
    }
  };
  return (
    <View style={{ gap: 8 }}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} accessibilityLabel={tr("Ride again")}
        onPress={() => setOpen(!open)} style={{ minHeight: 32, justifyContent: "center" }}>
        <Text style={{ fontWeight: "700", color: C.info }}>{open ? "▾" : "▸"} Ride again</Text>
      </Pressable>
      {open ? (
        <>
          <TimePicker label="New pickup time" value={at} onChange={setAt} />
          <Button label="Request offers for this trip" onPress={book} />
        </>
      ) : null}
    </View>
  );
}

export function receiptLines(p: Pricing): [string, number][] {
  const lines: [string, number][] = [];
  if (p.suggested_fare_cents !== undefined && p.driver_raise_cents) {
    lines.push(["Suggested fare", p.suggested_fare_cents], [p.driver_raise_cents > 0 ? "Driver's raise" : "Driver's discount", p.driver_raise_cents]);
  } else lines.push(["Driver's fare", p.driver_fare_cents ?? p.driver_payout_cents]);
  if (p.insurance_cents) lines.push(["Trip insurance (passed through)", p.insurance_cents]);
  if (p.external_fee_cents) lines.push(["Airport fee (passed through)", p.external_fee_cents]);
  if (p.estimated_processing_cents || !p.collection) lines.push(["Card processing (passed through)", p.estimated_processing_cents ?? 0]);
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
      <Sheet title={r.journey ? "Invoice" : "Receipt"} visible={open} onClose={() => setOpen(false)}>
        <View testID="receipt" style={{ gap: 4 }}>
          {r.journey ? <Text testID="invoice-number" style={{ fontWeight: "800", color: C.ink }}>{"Invoice " + r.journey.invoice_number}</Text> : null}
          {r.booking_ref ? <Text testID="booking-ref" style={{ color: C.muted, fontSize: 13 }}>{"Booking " + r.booking_ref}</Text> : null}
          <Text style={{ fontWeight: "700", color: C.ink }}>{routeText(r)}</Text>
          {r.journey ? <Muted small>{`Picked up ${when(r.journey.picked_up_at)} · ${r.journey.ride_minutes} min in the car`}</Muted> : null}
          {r.trip_profile?.profile === "BUSINESS" ? <Muted small testID="receipt-business">{"Business ride · " + r.trip_profile.company +
            (r.trip_profile.expense_code ? " · code " + r.trip_profile.expense_code : "") + (r.trip_profile.purpose ? " · " + r.trip_profile.purpose : "")}</Muted> : null}
          <Muted small>{"Pickup " + when(r.pickup_at) + (r.completed_at ? " · completed " + when(r.completed_at) : "")}</Muted>
          <Muted small>{"Driver: " + niceName(r.driver) + (r.distance_miles10 ? " · " + (r.distance_miles10 / 10).toFixed(1) + " mi" : "")}</Muted>
          {receiptLines(p).map(([label, cents]) => line(label, cents))}
          {line("Total", p.total_cents, true)}
          {r.tip?.amount_cents ? (
            <View testID="receipt-tip">
              {line("Tip, all to your driver", r.tip.amount_cents)}
              {r.tip.card_cost_cents ? line("Card cost on the tip", r.tip.card_cost_cents) : null}
              {line("Total with tip", p.total_cents + r.tip.total_cents, true)}
            </View>
          ) : null}
          {extrasLines(r).length ? (
            <View testID="receipt-extras">
              {extrasLines(r).map(([label, cents]) => <React.Fragment key={label}>{line(label, cents)}</React.Fragment>)}
            </View>
          ) : null}
          <Muted small>The driver keeps the whole fare. RideGuru takes no commission. Test mode: no real card was charged.</Muted>
        </View>
      </Sheet>
    </>
  );
}

type TripLink = components["schemas"]["TripLink"];
type TripLinkStatus = components["schemas"]["TripLinkStatus"];
const links: Record<string, string> = {};

/** "Share trip with family": a link anyone can open to follow the ride until drop-off. */
export function ShareTripBox({ r }: { r: R }) {
  const { api, conn, toast } = useApp();
  const [open, setOpen] = useState(false);
  const [link, setLink] = useState<string | null>(links[r.id] ?? null);
  const [status, setStatus] = useState<TripLinkStatus | null>(null);
  const origin = conn.baseUrl || (globalThis as { location?: { origin: string } }).location?.origin || "";
  const toggle = async () => {
    setOpen(!open);
    if (!open && !link) {
      try { setStatus(await api.get<TripLinkStatus>("/requests/{id}/share", r.id)); } catch { /* shown as not active */ }
    }
  };
  const create = async () => {
    try {
      const res = await api.post<TripLink>("/requests/{id}/share", {}, { id: r.id, action: "share:" + r.id + ":" + Date.now() });
      links[r.id] = origin + res.path;
      setLink(links[r.id]);
      toast("Trip link ready. It stops working at drop-off.");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const stop = async () => {
    try {
      await api.post("/requests/{id}/share-stop", {}, { id: r.id, action: "share-stop:" + r.id + ":" + Date.now() });
      delete links[r.id];
      setLink(null);
      setStatus({ active: false, expires_at: null });
      toast("Trip link stopped");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const send = async () => {
    if (!link) return;
    try {
      await Share.share({ message: tr("Follow my RideGuru trip") + ": " + link, url: link });
    } catch {
      /* the link stays on screen to copy */
    }
  };
  const active = !!link || !!status?.active;
  return (
    <View style={{ gap: 8, borderWidth: 1, borderColor: C.line, borderRadius: 12, padding: 12 }}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} accessibilityLabel={tr("Share trip with family")}
        onPress={toggle} style={{ minHeight: 32, justifyContent: "center" }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>Share trip with family</Text>
      </Pressable>
      {open ? (
        <>
          <Muted small>Anyone with the link sees the trip's progress, the driver, the car and plate, and the car's position while the driver shares it. Never your name or price. It stops working at drop-off.</Muted>
          {link ? <Text testID="trip-link" selectable style={{ color: C.ink }}>{link}</Text> : null}
          {link ? <Button label="Send link" onPress={send} /> : null}
          {!link && status?.active ? <Muted small>A trip link is active. Make a new one to send it again (the old one stops working).</Muted> : null}
          <Button kind={link ? "ghost" : undefined} label={active ? "Make a new link" : "Create trip link"} onPress={create} />
          {active ? <Button kind="danger" label="Stop sharing trip" onPress={stop} /> : null}
        </>
      ) : null}
    </View>
  );
}
