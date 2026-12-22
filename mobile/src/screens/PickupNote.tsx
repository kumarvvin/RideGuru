// SPDX-License-Identifier: AGPL-3.0-only
// #91: a note for the driver at pickup. The rider edits it until the ride starts; only the
// assigned driver sees it.
import React, { useState } from "react";
import { View } from "react-native";
import type { Ride } from "../api/client";
import { useApp } from "../app-context";
import { Banner, Button, Field, Muted, Row } from "../ui";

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
