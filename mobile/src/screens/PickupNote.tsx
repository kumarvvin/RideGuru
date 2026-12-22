// SPDX-License-Identifier: AGPL-3.0-only
// #91: a note for the driver at pickup. The rider edits it until the ride starts; only the
// assigned driver sees it.
import React, { useState } from "react";
import { View } from "react-native";
import type { components } from "../api/schema";
import type { Ride } from "../api/client";
import { useApp } from "../app-context";
import { miles, money } from "../format";
import { useSavedPlaces, type SavedPoint } from "../places";
import { Banner, Button, Card, Field, Muted, Row, Text } from "../ui";
import { PlaceSearch, type Point } from "./WhereTo";

type DropoffChange = components["schemas"]["DropoffChange"];

export function PickupNoteBox({ r }: { r: Ride }) {
  const { api, toast, refresh } = useApp();
  const note = r.pickup_note;
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(note?.text ?? "");
  const editable = r.status === "REQUESTED" || r.status === "ASSIGNED";
  if (!editable) return note ? <Muted small>{`Note for the driver: ${note.text}`}</Muted> : null;
  const save = async (value: string | null) => {
    try {
      await api.post("/requests/{id}/pickup-note", { note: value }, { id: r.id, action: "note:" + r.id + ":" + (value ?? "") });
      toast(value ? "Your driver will see the note." : "Note removed.");
      setOpen(false);
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  if (!open) {
    return (
      <Row style={{ gap: 8, flexWrap: "wrap" }}>
        <Muted small>{note ? `Note for the driver: ${note.text}` : "No note for the driver"}</Muted>
        <Button kind="ghost" testID={"edit-note-" + r.id} label={note ? "Edit" : "Add a note"} onPress={() => { setText(note?.text ?? ""); setOpen(true); }} />
      </Row>
    );
  }
  return (
    <View style={{ gap: 8 }}>
      <Field label="Note for the driver" value={text} onChangeText={setText} maxLength={200} placeholder="Gate code, which door, where to wait" />
      <Row style={{ gap: 8 }}>
        <Button label="Save note" onPress={() => save(text.trim() || null)} />
        {note ? <Button kind="ghost" label="Remove" onPress={() => save(null)} /> : null}
      </Row>
      <Muted small>Only your driver sees it. Phone numbers and emails are hidden.</Muted>
    </View>
  );
}

export function DriverNote({ r }: { r: Ride }) {
  return r.pickup_note ? <Banner>{`Note from your rider: ${r.pickup_note.text}`}</Banner> : null;
}

// #93: change the drop-off on a city ride. Preview the new price, send it; the driver accepts or declines.
export function DropoffChangeBox({ r }: { r: Ride }) {
  const { api, toast, refresh, conn } = useApp();
  const who = (conn.mode === "demo" ? conn.actor : conn.session?.account.username) ?? "guest";
  const places = useSavedPlaces(api, who);
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<DropoffChange | null>(null);
  const c = r.dropoff_change;
  const live = r.status === "ASSIGNED" || r.status === "IN_PROGRESS";
  if (r.direction !== "CITY" || !r.dropoff_point || r.sharing) return null;
  const run = async (fn: () => Promise<unknown>, done?: string) => {
    try { await fn(); if (done) toast(done); } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  const plain = (p: Point) => ({ lat: p.lat, lon: p.lon, label: p.label });
  const show = (p: Point | null) => p && run(async () => {
    const res = await api.post<{ dropoff_change: DropoffChange }>("/requests/{id}/dropoff-change",
      { expected_version: r.version, destination: plain(p), preview: true }, { id: r.id, action: "drop-preview:" + r.id + ":" + Date.now() });
    setPreview(res.dropoff_change);
  });
  const status = c?.status === "PENDING"
    ? <Banner>{`Waiting for your driver to accept the new drop-off: ${c.destination.label} · ${money(c.new_total_cents)} total`}</Banner>
    : c?.status === "DECLINED" ? <Muted small>Your driver declined the new drop-off. Your original drop-off stays.</Muted>
    : c?.status === "ACCEPTED" ? <Muted small>{`Drop-off changed to ${c.destination.label}.`}</Muted> : null;
  if (c?.status === "PENDING") {
    return (
      <View style={{ gap: 6 }}>
        {status}
        <Button kind="ghost" label="Withdraw" onPress={() => run(() => api.post("/requests/{id}/dropoff-change/withdraw", { expected_version: r.version }, { id: r.id, action: "drop-withdraw:" + r.id + ":" + r.version }))} />
      </View>
    );
  }
  if (!live) return status;
  if (!open) return <View style={{ gap: 6 }}>{status}<Button kind="ghost" testID={"change-dropoff-" + r.id} label="Change drop-off" onPress={() => setOpen(true)} /></View>;
  const recent = [places.saved.home, places.saved.work, ...places.others].filter((p): p is SavedPoint => !!p);
  return (
    <View style={{ gap: 8 }}>
      <PlaceSearch label="new drop-off" value={null} onPick={show} recent={recent} />
      {preview ? (
        <Card>
          <Text style={{ fontWeight: "700" }}>{preview.destination.label}</Text>
          <Muted small>{`About ${miles(preview.distance_miles10)} · new total ${money(preview.new_total_cents)} (${preview.difference_cents >= 0 ? "+" : "−"}${money(Math.abs(preview.difference_cents))})`}</Muted>
          <Row style={{ gap: 8 }}>
            <Button label="Send to driver" onPress={() => run(async () => {
              await api.post("/requests/{id}/dropoff-change", { expected_version: r.version, destination: plain(preview.destination as Point) }, { id: r.id, action: "drop:" + r.id + ":" + r.version });
              setOpen(false); setPreview(null);
            }, "Sent. Your driver will accept or decline.")} />
            <Button kind="ghost" label="Cancel" onPress={() => { setOpen(false); setPreview(null); }} />
          </Row>
        </Card>
      ) : <Button kind="ghost" label="Cancel" onPress={() => setOpen(false)} />}
    </View>
  );
}

export function DropoffAsk({ r }: { r: Ride }) {
  const { api, toast, refresh } = useApp();
  const c = r.dropoff_change;
  if (!c || c.status !== "PENDING" || !(r.status === "ASSIGNED" || r.status === "IN_PROGRESS")) return null;
  const answer = async (accept: boolean) => {
    try {
      await api.post("/requests/{id}/dropoff-change/answer", { expected_version: r.version, accept }, { id: r.id, action: "drop-answer:" + r.id + ":" + r.version });
      toast(accept ? "New drop-off accepted." : "Declined. The original drop-off stays.");
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  return (
    <Banner kind="warn">
      {`New drop-off requested: ${c.destination.label} · ${miles(c.distance_miles10)} · your fare ${money(c.pricing.driver_fare_cents)}`}
      <Row style={{ gap: 8, marginTop: 8 }}>
        <Button label="Accept" testID={"accept-dropoff-" + r.id} onPress={() => answer(true)} />
        <Button kind="ghost" label="Decline" onPress={() => answer(false)} />
      </Row>
    </Banner>
  );
}
