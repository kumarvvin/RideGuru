// SPDX-License-Identifier: AGPL-3.0-only
// Driver verification (quick demo). Test mode sends a SAMPLE scan with a test scenario to a
// simulated verification vendor; a real build uses the vendor's camera kit on iOS and Android.
import React, { useState } from "react";
import { View } from "react-native";
import type { components } from "../api/schema";
import { useAct, useApp, useLoad } from "../app-context";
import { when } from "../format";
import { Banner, Button, C, Card, Chip, Choices, Field, H2, Muted, Row, Segmented, Text } from "../ui";

type Verification = components["schemas"]["Verification"];
type Doc = "DRIVERS_LICENSE" | "US_PASSPORT" | "US_PASSPORT_CARD" | "GREEN_CARD" | "EAD" | "EAD_RENEWAL_RECEIPT";
type Scenario = "CLEAN" | "BARCODE_MISMATCH" | "RECORDS_NO_MATCH" | "FACE_NO_MATCH" | "BACKGROUND_RECORD" | "UNREADABLE";
type Work = "US_CITIZEN" | "PERMANENT_RESIDENT" | "WORK_PERMIT";

const DOC_NAMES: Record<Doc, string> = { DRIVERS_LICENSE: "Driver's license", US_PASSPORT: "U.S. passport", US_PASSPORT_CARD: "U.S. passport card",
  GREEN_CARD: "Green card", EAD: "Work permit (EAD)", EAD_RENEWAL_RECEIPT: "Permit renewal receipt" };
const WORK_NAMES: Record<Work, string> = { US_CITIZEN: "U.S. citizen", PERMANENT_RESIDENT: "Permanent resident", WORK_PERMIT: "Work permit" };
const STATUS: Record<string, string> = { NOT_STARTED: "Not verified yet", CHECKING: "Checking", NEEDS_REVIEW: "With the co-op team",
  ACTIVE: "Verified", PAUSED: "Paused: a document expired", NOT_APPROVED: "Not approved" };
const SCENARIOS: [Scenario, string][] = [["CLEAN", "Everything matches"], ["BARCODE_MISMATCH", "Barcode doesn't match"],
  ["RECORDS_NO_MATCH", "State records don't match"], ["FACE_NO_MATCH", "Selfie doesn't match"], ["BACKGROUND_RECORD", "Background record"], ["UNREADABLE", "Blurry scan"]];
const inDays = (n: number) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);

export function useVerification() {
  const { api, conn } = useApp();
  // Signed-in pilot: only when the server has driver checks switched on (#127); otherwise it answers 409.
  const { data } = useLoad(() => (conn.mode === "pilot" ? api.get<Verification>("/verification").catch(() => null) : api.get<Verification>("/verification")), [conn.mode]);
  return data;
}

function ScanBox({ kind, v }: { kind: Doc; v: Verification }) {
  const { api } = useApp();
  const act = useAct();
  const dated = kind === "DRIVERS_LICENSE" || kind === "EAD" || kind === "EAD_RENEWAL_RECEIPT";
  const [scenario, setScenario] = useState<Scenario>("CLEAN");
  const [expires, setExpires] = useState(inDays(kind === "EAD" ? 300 : kind === "EAD_RENEWAL_RECEIPT" ? 500 : 1200));
  return (
    <View style={{ gap: 6 }}>
      <Text style={{ fontWeight: "700", color: C.ink }}>{"Scan your " + DOC_NAMES[kind].toLowerCase()}</Text>
      <Muted small>{kind === "DRIVERS_LICENSE" ? "Front, a short tilt for the hologram, the barcode on the back, then a selfie. Only in the app; no photo uploads." : "In the app's camera, in good light."}</Muted>
      <Choices label="Test scenario" value={scenario} onChange={setScenario} options={SCENARIOS} />
      {dated ? <Field label="End date on the document" value={expires} onChangeText={setExpires} testID={"expires-" + kind} /> : null}
      <Button label={"Scan " + DOC_NAMES[kind].toLowerCase() + " (test)"} testID={"scan-" + kind}
        onPress={act(() => api.post("/verification/scan", { document: kind, scenario, expires_on: dated ? expires : null },
          { action: `scan:${kind}:${scenario}:${expires}:${v.version}` }), "Scanned. Checking now.")} />
    </View>
  );
}

export function VerificationCard({ v }: { v: Verification }) {
  const { api } = useApp();
  const act = useAct();
  const [msg, setMsg] = useState("");
  const needs = v.needs ?? [];
  const work = v.work_status as Work | null;
  const today = new Date().toISOString().slice(0, 10);
  const due = (v.reminders ?? []).map((r) => r.split(":")).filter(([, end]) => end >= today);
  const workDocs: Record<string, Doc> = { US_PASSPORT: "US_PASSPORT", GREEN_CARD: "GREEN_CARD", EAD: "EAD" };
  return (
    <Card>
      <Row style={{ justifyContent: "space-between" }}><H2>Driver verification</H2><Chip warn={v.status !== "ACTIVE"}>{STATUS[v.status]}</Chip></Row>
      {Object.values(v.documents).map((d) => (
        <Row key={d.kind} style={{ justifyContent: "space-between" }}>
          <Text style={{ color: C.ink }}>{DOC_NAMES[d.kind as Doc]}</Text>
          <Muted small>{d.expires_on ? "until " + d.expires_on : "no end date"}</Muted>
        </Row>
      ))}
      {work ? <Muted small>{"Work: " + WORK_NAMES[work]}</Muted> : null}
      {v.reason_text.map((t) => <Banner key={t} kind="warn">{t}</Banner>)}
      {v.status === "ACTIVE" && due.length ? <Banner kind="warn">{`${DOC_NAMES[(due[due.length - 1][0] === "EAD" ? "EAD" : "DRIVERS_LICENSE") as Doc]} ends ${due[due.length - 1][1]}. Scan the new one before then, or you'll be paused.`}</Banner> : null}
      {v.status === "NEEDS_REVIEW" ? <Muted small>A person on the co-op's Membership team is checking this. You'll see the answer here.</Muted> : null}
      {v.notice ? (
        <>
          <Banner kind="warn">{`Notice: ${v.notice.reason}. You can respond before ${when(v.notice.final_decision_after ?? v.notice.sent_at)}; a person reads every response.`}</Banner>
          {v.dispute ? <Muted small>{"Your response was sent " + when(v.dispute.at) + "."}</Muted> : (
            <>
              <Field label="Your response" value={msg} onChangeText={setMsg} multiline testID="dispute" />
              <Button kind="ghost" label="Send response" onPress={act(() => api.post("/verification/dispute", { message: msg }, { action: "dispute:" + v.version }), "Sent. The team will read it.")} />
            </>
          )}
        </>
      ) : null}
      {needs.includes("DRIVERS_LICENSE") || (v.status === "PAUSED" && v.reasons.includes("EXPIRED_LICENSE")) ? <ScanBox kind="DRIVERS_LICENSE" v={v} /> : null}
      {needs.includes("WORK_STATUS") || v.status !== "ACTIVE" ? (
        <View style={{ gap: 6 }}>
          <Segmented label="Citizenship or work permit" value={(work ?? "") as Work} options={Object.entries(WORK_NAMES) as [Work, string][]}
            onChange={(k: Work) => act(() => api.post("/verification/work-status", { work_status: k }, { action: "work-status:" + k + ":" + v.version }))()} />
          <Muted small>{work === "US_CITIZEN" ? "Scan a U.S. passport or passport card. A driver's license doesn't show citizenship."
            : work === "PERMANENT_RESIDENT" ? "Scan your green card. It isn't checked again when the card expires."
            : work === "WORK_PERMIT" ? "Scan your work permit (EAD). A person checks it, and you'll be reminded before it ends."
            : "Choose one. You'll scan the matching document."}</Muted>
        </View>
      ) : null}
      {needs.filter((n) => workDocs[n]).map((n) => <ScanBox key={n} kind={workDocs[n]} v={v} />)}
      {work === "WORK_PERMIT" && v.documents.EAD && (v.status === "PAUSED" || due.some(([d]) => d === "EAD")) ? <ScanBox kind="EAD_RENEWAL_RECEIPT" v={v} /> : null}
    </Card>
  );
}
