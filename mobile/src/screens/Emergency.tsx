// SPDX-License-Identifier: AGPL-3.0-only
// #90: emergency contacts and SOS. Messages are simulated in this test version; SOS never replaces 911.
import React, { useState } from "react";
import { Linking, View } from "react-native";
import type { components } from "../api/schema";
import type { Ride } from "../api/client";
import { useApp, useLoad } from "../app-context";
import { count } from "../format";
import { Banner, Button, Card, Field, H2, Muted, Row, Text } from "../ui";

type Contacts = components["schemas"]["EmergencyContact"][];
type Alert = components["schemas"]["SosAlert"];

export function SosButton({ r, onDone }: { r: Ride; onDone: () => void }) {
  const { api, toast, refresh } = useApp();
  if (r.status !== "ASSIGNED" && r.status !== "IN_PROGRESS") return null;
  const send = async () => {
    try {
      const a = await api.post<Alert>("/requests/{id}/sos", {}, { id: r.id, action: "sos:" + r.id + ":" + Date.now() });
      toast(a.contacts_alerted ? `SOS sent to ${count(a.contacts_alerted, "contact")} (simulated). Call 911 if you are in danger.`
        : "SOS recorded. Add emergency contacts in Account so they can be alerted. Call 911 if you are in danger.");
      onDone();
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  return <Button kind="danger" testID={"sos-" + r.id} label="Send SOS to my emergency contacts" onPress={send} />;
}

export function SosBanner({ r }: { r: Ride }) {
  const { api, toast, refresh } = useApp();
  const { data } = useLoad(() => api.get<Alert[]>("/sos"));
  const a = (data ?? []).find((x) => x.ride_id === r.id && x.status === "ACTIVE");
  if (!a) return null;
  const safe = async () => {
    try {
      await api.post("/sos/{id}/safe", {}, { id: a.id, action: "sos-safe:" + a.id });
      toast("Glad you're safe. Your contacts were told (simulated).");
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  return (
    <Banner kind="warn">
      {`SOS is on · ${a.contacts_alerted ? count(a.contacts_alerted, "contact") + " alerted with a trip link (simulated)" : "no contacts to alert"}. ${a.call_911}`}
      <Row style={{ gap: 8, marginTop: 8 }}>
        <Button label="Call 911" onPress={() => { Linking.openURL("tel:911").catch(() => toast("Dial 911 from your phone.", true)); }} />
        <Button kind="ghost" testID={"safe-" + a.id} label="I'm safe" onPress={safe} />
      </Row>
    </Banner>
  );
}

export function EmergencyCard() {
  const { api, toast } = useApp();
  const { data, reload } = useLoad(() => api.get<{ contacts: Contacts; max: number }>("/emergency-contacts"));
  const [name, setName] = useState("");
  const [number, setNumber] = useState("");
  const run = async (fn: () => Promise<unknown>, done?: string) => {
    try { await fn(); if (done) toast(done); } catch (e) { toast((e as Error).message, true); }
    reload();
  };
  const contacts = data?.contacts ?? [];
  return (
    <Card>
      <H2>Emergency contacts</H2>
      <Muted small>If you press SOS on a ride, they get a link to follow it. Test version: messages are simulated and only 555-0100 to 555-0199 numbers work.</Muted>
      {contacts.map((c) => (
        <Row key={c.id} style={{ justifyContent: "space-between" }}>
          <Text>{`${c.name} · ${c.number_hint}`}</Text>
          <Button kind="ghost" label="Remove" onPress={() => run(() => api.post("/emergency-contacts/{id}/delete", {}, { id: c.id, action: "ec-del:" + c.id }))} />
        </Row>
      ))}
      {data && contacts.length < data.max ? (
        <View style={{ gap: 8 }}>
          <Field label="Name" value={name} onChangeText={setName} maxLength={40} testID="ec-name" />
          <Field label="Test number" value={number} onChangeText={setNumber} placeholder="713-555-0142" keyboardType="phone-pad" testID="ec-number" />
          <Button kind="ghost" label="Add contact" onPress={() => run(async () => {
            await api.post("/emergency-contacts", { name: name.trim(), number: number.trim() }, { action: "ec:" + number.replace(/\D/g, "") + ":" + Date.now() });
            setName(""); setNumber("");
          }, "Emergency contact saved.")} />
        </View>
      ) : data ? <Muted small>{`You've saved the most contacts (${data.max}).`}</Muted> : null}
    </Card>
  );
}
