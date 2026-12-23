// SPDX-License-Identifier: AGPL-3.0-only
// #135: your safety reports, SOS alerts and help requests: reference, where each one is, what happens next,
// RideGuru's messages (fixed texts) and the closure reason. Staff notes and names never reach this list.
import React from "react";
import { View } from "react-native";
import type { components } from "../api/schema";
import { useApp, useLoad } from "../app-context";
import { clock, when } from "../format";
import { Button, Card, Chip, H2, Muted, Row, Text } from "../ui";

type MyCase = components["schemas"]["MyCase"];

const STATUS: Record<MyCase["status"], string> = {
  RECEIVED: "Received", IN_REVIEW: "Being worked on", WAITING_ON_YOU: "Waiting for you",
  WITH_SAFETY_TEAM: "With our safety team", WITH_FINANCE_TEAM: "With our finance team", CLOSED: "Closed",
};
const KIND: Record<MyCase["kind"], string> = { safety: "Safety report", sos: "SOS alert", support: "Help request" };
const REPLY = { STILL_NEED_HELP: "I still need help", NO_LONGER_NEEDED: "I don't need help any more" } as const;

export function CasesCard() {
  const { api, toast } = useApp();
  const { data, error, reload } = useLoad(() => api.get<MyCase[]>("/my-cases"));
  const reply = async (c: MyCase, o: keyof typeof REPLY) => {
    try {
      await api.post("/my-cases/{id}/reply", { kind: c.kind, reply: o }, { id: c.id, action: `case-reply:${c.id}:${o}:${c.messages.length}` });
      toast("Sent. We'll update you here.");
    } catch (e) { toast((e as Error).message, true); }
    reload();
  };
  return (
    <Card>
      <View testID="my-cases"><H2>Help requests</H2></View>
      <Muted small>Reports and requests you've sent us. Test version: replies come from our test team.</Muted>
      {error ? <Muted small>Couldn't load your requests. Try again soon.</Muted> : null}
      {data && !data.length ? <Muted small testID="cases-empty">Nothing here. If something goes wrong on a ride, open Help on that ride.</Muted> : null}
      {(data ?? []).map((c) => (
        <View key={c.kind + c.id} style={{ gap: 6 }} testID={"case-" + c.case_ref}>
          <Row style={{ justifyContent: "space-between" }}>
            <Text style={{ fontWeight: "700" }}>{`${KIND[c.kind]} · ${c.case_ref}`}</Text>
            <Chip warn={c.status === "WAITING_ON_YOU"}>{STATUS[c.status]}</Chip>
          </Row>
          <Muted small>{(c.booking_ref ? `Booking ${c.booking_ref} · ` : "") + when(c.opened_at)}</Muted>
          {c.next_step ? <Text>{c.next_step}</Text> : null}
          {c.closure ? <Text testID={"case-closure-" + c.case_ref}>{c.closure}</Text> : null}
          {c.messages.map((m, i) => (
            <Muted small key={i}><Text style={{ fontWeight: "700" }}>{m.from === "RIDEGURU" ? "RideGuru" : "You"}</Text>{` · ${clock(m.at)} — `}<Text>{m.text}</Text></Muted>
          ))}
          {c.can_reply ? (
            <Row style={{ gap: 8, flexWrap: "wrap" }}>
              {c.reply_options.map((o) => <Button key={o} kind="ghost" testID={`case-reply-${o}`} label={REPLY[o]} onPress={() => reply(c, o)} />)}
            </Row>
          ) : null}
          {c.case_actions.map((a) => (
            <Button key={a} kind="ghost" testID={`case-${a.toLowerCase()}`} label={a === "WITHDRAW" ? "Withdraw this request" : "Reopen this request"}
              onPress={async () => {
                try {
                  await api.post(a === "WITHDRAW" ? "/support-cases/{id}/withdraw" : "/support-cases/{id}/reopen", { expected_version: c.version ?? 0 },
                    { id: c.id, action: `case-${a.toLowerCase()}:${c.id}:${c.version}` });
                  toast(a === "WITHDRAW" ? "Withdrawn. You can reopen it once." : "Reopened. We'll pick it up again.");
                } catch (e) { toast((e as Error).message, true); }
                reload();
              }} />
          ))}
        </View>
      ))}
    </Card>
  );
}
