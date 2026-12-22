// SPDX-License-Identifier: AGPL-3.0-only
// Masked contact during a trip (sandbox): in-app messages with numbers and emails
// hidden, and a test proxy number instead of anyone's real phone number.
import React, { useState } from "react";
import { Pressable, TextInput, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useApp, useLoad } from "../app-context";
import { clock } from "../format";
import { tr } from "../i18n";
import { Banner, Button, C, Muted, Row, Text, s } from "../ui";

type Messages = components["schemas"]["TripMessages"];
type MaskedCall = components["schemas"]["MaskedCall"];

const QUICK: Record<"rider" | "driver", string[]> = {
  rider: ["I'm at the curb", "At baggage claim", "Wearing a blue jacket", "I'll be there in 2 minutes", "Where are you?"],
  driver: ["I'm here", "Running 5 minutes late", "Stuck in traffic", "Where should we meet?"],
};

export function ContactBox({ r }: { r: Ride }) {
  const { api, role, toast } = useApp();
  const me = role === "driver" ? "driver" : "rider";
  const peer = me === "driver" ? "rider" : "driver";
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [call, setCall] = useState<MaskedCall | null>(null);
  const { data, error, reload } = useLoad(() => api.get<Messages>("/requests/{id}/messages", r.id), [r.id]);
  const theirs = (data?.messages ?? []).filter((m) => !m.mine).length;
  const send = async (text: string) => {
    if (!text.trim()) return;
    try {
      const res = await api.post<Messages>("/requests/{id}/messages", { text }, { id: r.id, action: "msg:" + r.id + ":" + text });
      if (res.masked) toast("Numbers and emails are hidden in messages.");
      setDraft("");
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const title = (peer === "driver" ? "Message or call your driver" : "Message or call your rider");
  return (
    <View style={{ gap: 8, borderWidth: 1, borderColor: C.line, borderRadius: 12, padding: 12 }}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} accessibilityLabel={tr(title)}
        onPress={() => setOpen(!open)} style={{ minHeight: 32, justifyContent: "center" }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>{tr(title) + (theirs ? " · " + theirs : "")}</Text>
      </Pressable>
      {open ? (
        <View style={{ gap: 8 }}>
          {error ? <Muted small>{error}</Muted> : null}
          {(data?.messages ?? []).slice(-20).map((m) => (
            <Row key={m.id} style={{ alignItems: "flex-start" }}>
              <Text style={{ fontWeight: "700", color: C.ink, minWidth: 48 }}>{m.mine ? "You" : m.from === "DRIVER" ? "Driver" : "Rider"}</Text>
              <Text style={{ flex: 1, color: C.ink }}>{m.kind === "CALL" ? (m.mine ? "You called (test)" : "Test call from your " + peer) : m.text}</Text>
              <Muted small>{clock(m.at)}</Muted>
            </Row>
          ))}
          {data && !data.messages.length ? <Muted small>No messages yet.</Muted> : null}
          {call ? <Banner>{`Call ${call.display_number} to reach your ${peer}. Your numbers stay private. Test mode: no call is placed.`}</Banner> : null}
          {data?.can_send ? (
            <>
              <Row style={{ flexWrap: "wrap" }}>
                {QUICK[me].map((q) => (
                  <Pressable key={q} accessibilityRole="button" accessibilityLabel={tr(q)} onPress={() => send(q)}
                    style={{ borderWidth: 1, borderColor: C.line, borderRadius: 16, paddingHorizontal: 12, minHeight: 36, justifyContent: "center" }}>
                    <Text style={{ color: C.ink }}>{q}</Text>
                  </Pressable>
                ))}
              </Row>
              <TextInput accessibilityLabel={tr("Message")} value={draft} onChangeText={setDraft} maxLength={280}
                placeholder={tr("Write a message")} placeholderTextColor={C.muted} style={s.input} onSubmitEditing={() => send(draft)} />
              <Button label="Send" onPress={() => send(draft)} disabled={!draft.trim()} />
              <Button kind="ghost" label="Call (test)" onPress={async () => {
                try {
                  setCall(await api.post<MaskedCall>("/requests/{id}/call", {}, { id: r.id, action: "call:" + r.id + ":" + Date.now() }));
                  reload();
                } catch (e) {
                  toast((e as Error).message, true);
                }
              }} />
              <Muted small>Phone numbers and emails are hidden in messages.</Muted>
            </>
          ) : data ? <Muted small>Messages and calls are open only during an active trip.</Muted> : null}
        </View>
      ) : null}
    </View>
  );
}
