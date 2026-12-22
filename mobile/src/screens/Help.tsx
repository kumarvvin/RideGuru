// SPDX-License-Identifier: AGPL-3.0-only
// Help during or after a ride (safety reports, support cases), private ratings and flights.
import { SosButton } from "./Emergency";
import React, { useState } from "react";
import { Linking, View } from "react-native";
import type { Ride } from "../api/client";
import { useAct, useApp } from "../app-context";
import { FLIGHT_REASONS, HELP, HELP_NAMES, clock, friendly } from "../format";
import { Banner, Button, C, Choices, Field, Label, Muted, MultiChoices, Segmented, Sheet, Text } from "../ui";
import { TimePicker } from "./Book";

const ITEM_KINDS = ["LOST_ITEM", "FOUND_ITEM"];

/** "Get help" button plus its sheet. */
export function HelpButton({ r, compact }: { r: Ride; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button kind="ghost" label={compact ? "Help" : "Get help"} onPress={() => setOpen(true)} />
      {open ? <HelpSheet r={r} onClose={() => setOpen(false)} /> : null}
    </>
  );
}

function HelpSheet({ r, onClose }: { r: Ride; onClose: () => void }) {
  const { api, conn, role, toast, refresh } = useApp();
  const me = role === "driver" ? "driver" : "passenger";
  const [safety, setSafety] = useState(HELP.safety[0]);
  const kinds = HELP.support[me].filter((k) => r.status === "COMPLETED" || !ITEM_KINDS.includes(k));
  const [kind, setKind] = useState(kinds[0]);
  const [item, setItem] = useState(HELP.items[0]);
  const [share, setShare] = useState(false);
  const isItem = ITEM_KINDS.includes(kind);
  const send = (fn: () => Promise<unknown>, done: string) => async () => {
    try {
      await fn();
      toast(done);
      onClose();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      refresh();
    }
  };
  return (
    <Sheet title="Get help" visible onClose={onClose}>
      <Banner kind="warn">In danger? Call 911 now. RideGuru doesn't contact emergency services.</Banner>
      <Button label="Call 911" onPress={() => { Linking.openURL("tel:911").catch(() => toast("Dial 911 from your phone.", true)); }} />
      <SosButton r={r} onDone={onClose} />
      <Label>Report a safety problem · what happened?</Label>
      <Choices label="Safety problem" value={safety} onChange={setSafety} options={HELP.safety.map((k) => [k, HELP_NAMES[k]] as [string, string])} />
      <Button label="Send safety report" onPress={send(() => api.post("/requests/{id}/safety-report", { category: safety },
        { id: r.id, action: "safety:" + r.id + ":" + safety }), "Report sent privately. Support will review it.")} />
      {conn.mode === "pilot" ? (
        <View style={{ gap: 10, marginTop: 8 }}>
          <Label>Other help · what do you need help with?</Label>
          <Choices label="Help topic" value={kind} onChange={setKind} options={kinds.map((k) => [k, HELP_NAMES[k]] as [string, string])} />
          {isItem ? (
            <>
              <Label>Type of item</Label>
              <Choices label="Item type" value={item} onChange={setItem} options={HELP.items.map((k) => [k, HELP_NAMES[k]] as [string, string])} />
              <Segmented label="Share item type" value={share ? "share" : "private"} onChange={(v) => setShare(v === "share")}
                options={[["private", "Keep private"], ["share", "Share item type"]]} />
              <Muted small>Sharing shows only the item type to the other person. No contact details are shared.</Muted>
            </>
          ) : null}
          <Button kind="ghost" label="Open a support case" onPress={send(() => api.post("/requests/{id}/support", {
            kind, item_category: isItem ? item : null, share_with_counterpart: isItem && share,
          }, { id: r.id, action: "support:" + r.id + ":" + kind }), "Support case opened. We'll update you here.")} />
        </View>
      ) : null}
    </Sheet>
  );
}

/** Private 1–5 rating with up to 3 tags (signed-in mode, completed rides). */
export function RateButton({ r }: { r: Ride }) {
  const { api, role, toast, refresh } = useApp();
  const me = role === "driver" ? "driver" : "passenger";
  const [open, setOpen] = useState(false);
  const [rating, setRating] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  return (
    <>
      <Button kind="ghost" label={role === "driver" ? "Rate rider" : "Rate"} onPress={() => setOpen(true)} />
      {open ? (
        <Sheet title={role === "driver" ? "Rate this rider" : "Rate your ride"} visible onClose={() => setOpen(false)}>
          <Muted small>Private: the other person never sees your rating.</Muted>
          <Choices label="Rating" value={rating} onChange={setRating}
            options={["1", "2", "3", "4", "5"].map((n) => [n, n + " ★"] as [string, string])} />
          <Label>What went well? (up to 3)</Label>
          <MultiChoices label="What went well" values={tags} onChange={setTags} max={3}
            options={HELP.feedback[me].map((t) => [t, HELP_NAMES[t]] as [string, string])} />
          <Button label="Submit rating" disabled={!rating} onPress={async () => {
            try {
              await api.post("/requests/{id}/feedback", { rating: Number(rating), tags }, { id: r.id, action: "feedback:" + r.id });
              toast("Thanks. Your rating was recorded.");
              setOpen(false);
            } catch (e) {
              toast((e as Error).message, true);
            } finally {
              refresh();
            }
          }} />
        </Sheet>
      ) : null}
    </>
  );
}

export type FlightPlan = { ride_id: string; flight_ref: string; scheduled_at: string; buffer_minutes: number };

/** Link a test flight to an airport ride, then act on delays (signed-in mode). */
export function FlightBox({ r, plan }: { r: Ride; plan?: FlightPlan }) {
  const { api, conn } = useApp();
  const act = useAct();
  const inbound = r.direction === "FROM_AIRPORT";
  const pickup = new Date(r.pickup_at).getTime();
  const [open, setOpen] = useState(false);
  const [ref, setRef] = useState("");
  const [at, setAt] = useState(() => new Date(inbound ? pickup - 30 * 60000 : pickup + ((r.duration_min ?? 60) + 120) * 60000));
  const [buffer, setBuffer] = useState(inbound ? "45" : "120");
  if (conn.mode !== "pilot" || r.direction === "CITY" || !["REQUESTED", "RECOVERY_PENDING", "ASSIGNED"].includes(r.status)) return null;
  const decide = (decision: string, label: string, done: string, kind: "primary" | "ghost" = "ghost") => (
    <Button kind={kind} label={label} onPress={act(() => api.post("/requests/{id}/flight-decision", { expected_version: r.version, decision },
      { id: r.id, action: "flight-decision:" + r.id + ":" + decision + ":" + r.version }), done)} />
  );
  if (!plan) {
    if (!open) return <Button kind="ghost" label="Add your flight (optional)" onPress={() => setOpen(true)} />;
    const buffers = inbound ? [15, 30, 45, 60, 90, 120, 180] : [90, 120, 150, 180, 240];
    return (
      <View style={{ gap: 10, borderWidth: 1, borderColor: C.line, borderRadius: 14, padding: 12 }}>
        <Muted small>{inbound ? "We'll suggest a later pickup if your flight lands late." : "We'll warn you if your pickup leaves too little time before your flight."}</Muted>
        <Field label="Test flight number" value={ref} onChangeText={(t) => setRef(t.toUpperCase())} placeholder="TEST-1234" autoCapitalize="characters" autoCorrect={false} maxLength={11} />
        <TimePicker label={inbound ? "Scheduled landing" : "Scheduled departure"} value={at} onChange={setAt} />
        <Label>{inbound ? "Pickup after landing" : "Arrive at the airport"}</Label>
        <Choices label="Flight buffer" value={buffer} onChange={setBuffer}
          options={buffers.map((m) => [String(m), inbound ? `${m} min after` : `${m} min before`] as [string, string])} />
        <Button label="Save flight" onPress={act(async () => {
          const flight = ref.trim();
          if (!/^TEST-[0-9]{1,6}$/.test(flight)) throw new Error("This test version only takes flight numbers like TEST-1234.");
          await api.post("/requests/{id}/flight-plan", { expected_version: r.version, flight_ref: flight, scheduled_at: at.toISOString(),
            buffer_minutes: Number(buffer) }, { id: r.id, action: "flight:" + r.id + ":" + flight + ":" + at.toISOString() + ":" + buffer });
          setOpen(false);
        }, "Flight saved. We'll tell you if it affects your pickup.")} />
      </View>
    );
  }
  const a = r.flight_advisory;
  const status = !a || a.status === "AWAITING_OBSERVATION" ? "waiting for updates" : friendly(a.status);
  return (
    <View style={{ gap: 8 }}>
      <Banner kind={a?.review_required ? "warn" : "info"}>
        Flight {plan.flight_ref} · {inbound ? "lands" : "departs"} {clock(plan.scheduled_at)} · {status}
        {a?.stale && a.status !== "AWAITING_OBSERVATION" ? " (no recent update)" : ""}
      </Banner>
      {a?.review_required ? (
        <>
          <Text style={{ fontWeight: "700", color: C.ink }}>{FLIGHT_REASONS[a.reason ?? ""] ?? "Please check your pickup time."}</Text>
          {a.proposed_pickup_at && new Date(a.proposed_pickup_at) > new Date(r.pickup_at) ? (
            <>
              {decide("APPLY_LATER_PICKUP", "Move pickup to " + clock(a.proposed_pickup_at), "Pickup moved to the later time.", "primary")}
              {a.driver_feasibility === "CONFLICT_OR_ELIGIBILITY"
                ? <Muted small>Your driver may not be able to make the new time. If not, we'll look for another driver.</Muted> : null}
            </>
          ) : null}
          {decide("KEEP_PICKUP", "Keep my pickup at " + clock(r.pickup_at), "Pickup time confirmed.")}
        </>
      ) : null}
      {decide("UNLINK", "Remove flight", "Flight removed.")}
    </View>
  );
}
