// SPDX-License-Identifier: AGPL-3.0-only
// Personal and Business travel (web: travelCard, tripProfileBlock, profileChip in web/app.html):
// a business profile, reward points, a business statement for expense reports, and
// tagging a ride as a work ride. Test mode: the payment preference is only a label.
import React, { useState } from "react";
import { Share, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useApp, useLoad } from "../app-context";
import { Button, C, Card, Chip, Field, H2, Muted, Row, Segmented, Text } from "../ui";
import { csvCell } from "./Economics";

type Travel = components["schemas"]["TravelProfiles"];
type BusinessStatement = components["schemas"]["BusinessStatement"];
type TripProfile = components["schemas"]["TripProfile"];
const PAY_NAMES: Record<string, string> = { BUSINESS_CARD: "Business card", COMPANY_BILLING: "Company billing" };
const dollars = (cents: number) => (cents / 100).toFixed(2);

export function useTravel() {
  const { api, role } = useApp();
  return useLoad(() => (role === "rider" ? api.get<Travel>("/travel-profiles") : Promise.resolve(null)), [role]);
}
export const businessOf = (t?: Travel | null) => t?.profiles.find((p) => p.kind === "BUSINESS");

export function businessCsv(st: BusinessStatement): string {
  const head = ["Date", "Invoice", "From", "To", "Company", "Expense code", "Purpose", "Paid with", "Payment", "Total", "Tip", "Tax"];
  const rows = st.rides.map((r) => [r.date, r.invoice_number, r.from_area, r.to_area ?? "", r.company ?? "", r.expense_code ?? "", r.purpose ?? "",
    PAY_NAMES[r.pay_with ?? ""] ?? "", (r.payment_status === "PAID" ? "Paid" : r.payment_status === "REFUNDED" ? "Refunded" : "Waiting"), dollars(r.total_cents), dollars(r.tip_cents), dollars(r.tax_cents)]);
  const total = ["Total", "", "", "", "", "", "", "", "", dollars(st.total_cents - st.tip_cents), dollars(st.tip_cents), ""];
  const paid = ["Paid", "", "", "", "", "", "", "", "", dollars(st.paid_cents), "", ""];
  const owed = ["Outstanding (not yet paid)", "", "", "", "", "", "", "", "", dollars(st.outstanding_cents), "", ""];
  return [head, ...rows, total, paid, owed].map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

export function TravelCard() {
  const { api, role, toast, refresh } = useApp();
  const { data: t } = useTravel();
  const [editing, setEditing] = useState(false);
  const [company, setCompany] = useState("");
  const [code, setCode] = useState("");
  const [payWith, setPayWith] = useState<"BUSINESS_CARD" | "COMPANY_BILLING">("BUSINESS_CARD");
  const [def, setDef] = useState<"PERSONAL" | "BUSINESS">("PERSONAL");
  const [period, setPeriod] = useState<"month" | "quarter" | "year" | "last-year">("month");
  if (role !== "rider" || !t) return null;
  const biz = businessOf(t);
  const edit = () => {
    setCompany(biz?.company ?? ""); setCode(biz?.expense_code ?? ""); setPayWith((biz?.pay_with as typeof payWith) ?? "BUSINESS_CARD"); setDef(t.default);
    setEditing(true);
  };
  const save = async (remove = false) => {
    try {
      if (remove) await api.post("/travel-profiles/business/remove", {}, { action: "travel:" + Date.now() });
      else await api.post("/travel-profiles/business", { company, expense_code: code || null, pay_with: payWith, default: def }, { action: "travel:" + Date.now() });
      toast(remove ? "Business profile removed" : "Business profile saved");
      setEditing(false);
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  const statement = async () => {
    try {
      const st = await api.get<BusinessStatement>("/travel-profiles/statement/{id}", period);
      if (!st.rides.length) { toast("No business rides in this period yet."); return; }
      await Share.share({ title: "RideGuru business rides", message: businessCsv(st) });
    } catch (e) { toast((e as Error).message, true); }
  };
  const row = (title: string, sub: string, on: boolean) => (
    <Row style={{ justifyContent: "space-between", padding: 10, borderRadius: 14, backgroundColor: C.surface2, borderWidth: 1, borderColor: C.line }}>
      <View style={{ flexShrink: 1 }}><Text style={{ color: C.ink, fontWeight: "700" }}>{title}</Text><Muted small>{sub}</Muted></View>
      {on ? <Chip ok>Default</Chip> : null}
    </Row>
  );
  return (
    <Card>
      <Row style={{ justifyContent: "space-between" }}><H2>Personal and Business</H2><Chip>{`★ ${t.rewards.points} points`}</Chip></Row>
      <Muted small testID="rewards">{t.rewards.note}</Muted>
      {row("Personal", "Your own rides, on your own card", t.default === "PERSONAL")}
      {biz && !editing ? (
        <>
          {row("Business · " + biz.company, (biz.expense_code ? "Code " + biz.expense_code + " · " : "") + (PAY_NAMES[biz.pay_with ?? ""] ?? ""), t.default === "BUSINESS")}
          <Row style={{ gap: 8, flexWrap: "wrap" }}>
            <Button kind="ghost" label="Edit business profile" onPress={edit} />
            <Button kind="ghost" label="Remove" onPress={() => save(true)} />
          </Row>
          <Segmented label="Business statement" value={period} onChange={setPeriod}
            options={[["month", "30 days"], ["quarter", "90 days"], ["year", "This year"], ["last-year", "Last year"]]} />
          <Button kind="ghost" testID="business-statement" label="Business statement (CSV)" onPress={statement} />
        </>
      ) : null}
      {!biz && !editing ? <Button kind="ghost" testID="add-business" label="Add a business profile" onPress={edit} /> : null}
      {editing ? (
        <View style={{ gap: 8 }}>
          <Field label="Company" value={company} onChangeText={setCompany} maxLength={60} placeholder="Company name" testID="biz-company" />
          <Field label="Expense code" value={code} onChangeText={setCode} maxLength={24} placeholder="Optional" />
          <Segmented label="Pay for work rides with" value={payWith} onChange={setPayWith}
            options={[["BUSINESS_CARD", "Business card"], ["COMPANY_BILLING", "Company billing"]]} />
          <Segmented label="Default when booking" value={def} onChange={setDef} options={[["PERSONAL", "Personal"], ["BUSINESS", "Business"]]} />
          <Muted small>Test mode: no real company account. Work rides are tagged on your receipts and in your business statement.</Muted>
          <Row style={{ gap: 8 }}>
            <Button label="Save business profile" testID="biz-save" onPress={() => save()} />
            <Button kind="ghost" label="Cancel" onPress={() => setEditing(false)} />
          </Row>
        </View>
      ) : null}
    </Card>
  );
}

/** "Business · Company · purpose", or "Mark as a work ride" (web: tripProfileBlock). */
export function TripProfileBox({ r }: { r: Ride & { trip_profile?: TripProfile } }) {
  const { api, toast, refresh } = useApp();
  const { data: t } = useTravel();
  const [open, setOpen] = useState(false);
  const [purpose, setPurpose] = useState("");
  const tag = async (profile: "PERSONAL" | "BUSINESS", why: string | null) => {
    try {
      await api.post("/requests/{id}/trip-profile", { profile, purpose: why }, { id: r.id, action: "tag:" + r.id + ":" + profile + ":" + (why ?? "") + ":" + Date.now() });
      toast(profile === "BUSINESS" ? "Marked as a work ride" : "Marked as personal");
      setOpen(false);
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  const tp = r.trip_profile;
  if (tp?.profile === "BUSINESS") {
    return (
      <Row style={{ gap: 8, flexWrap: "wrap" }}>
        <Chip>{"Business · " + tp.company + (tp.purpose ? " · " + tp.purpose : "")}</Chip>
        <Button kind="ghost" label="Make personal" onPress={() => tag("PERSONAL", null)} />
      </Row>
    );
  }
  if (!businessOf(t)) return null;
  if (!open) return <Button kind="ghost" testID={"tag-business-" + r.id} label="Mark as a work ride" onPress={() => setOpen(true)} />;
  return (
    <View style={{ gap: 8 }}>
      <Field label="Purpose (optional)" value={purpose} onChangeText={setPurpose} maxLength={60} placeholder="e.g. client visit" />
      <Button label="Save" onPress={() => tag("BUSINESS", purpose.trim() || null)} />
    </View>
  );
}

/** What actually happened on a completed ride (web: journeyLine). */
export function JourneyLine({ r }: { r: Ride }) {
  const j = r.journey;
  if (!j) return null;
  const t = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return (
    <View testID="journey" style={{ gap: 2, padding: 10, borderRadius: 14, backgroundColor: C.surface2, borderWidth: 1, borderColor: C.line }}>
      <Row style={{ justifyContent: "space-between" }}>
        <Text style={{ color: C.ink, fontSize: 13 }}>{"Picked up " + t(j.picked_up_at) + (j.pickup_on_time ? " · on time" : "")}</Text>
        <Text style={{ color: C.ink, fontSize: 13 }}>{"Dropped off " + t(j.dropped_off_at)}</Text>
      </Row>
      <Muted small>{j.ride_minutes + " min in the car" + (j.booked_minutes ? ` (about ${j.booked_minutes} planned)` : "") +
        (j.distance_miles10 ? ` · ${(j.distance_miles10 / 10).toFixed(1)} mi` : "") + " · Invoice " + j.invoice_number}</Muted>
    </View>
  );
}
