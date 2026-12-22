// SPDX-License-Identifier: AGPL-3.0-only
// The rider's live trip (web: liveHero, stepper, driverRow, doneCard in web/app.html):
// "Driver arriving in N min", progress, driver and car with plate, and the trip-complete card.
import { extrasLines, extraTotal } from "./Extras";
import { BlockDriverButton } from "./Blocks";
import React, { useState } from "react";
import { Pressable, TextInput, View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useApp } from "../app-context";
import { HELP, HELP_NAMES, VEHICLE_NAMES, clock, count, ends, money, niceName, routeText, when } from "../format";
import { tr } from "../i18n";
import { Banner, Button, C, Card, Chip, Muted, Row, Text, s } from "../ui";
import { HelpButton } from "./Help";
import { RiderPay } from "./Pay";
import { ReceiptButton } from "./SelfServe";
import { TripMap } from "./Tracking";
import { JourneyLine, TripProfileBox } from "./Travel";

type Card_ = components["schemas"]["DriverCard"];
type LiveRide = Ride & { driver_card?: Card_; pickup_eta_min?: number; dropoff_eta_min?: number; pickup_eta_status?: "DELAYED"; completed_at?: string;
  pickup_identity?: { vehicle_class: string; sample_plate?: string } };

const COLOR_NAMES: Record<string, string> = { GRAY: "Gray", WHITE: "White", BLACK: "Black", BLUE: "Blue", SILVER: "Silver", RED: "Red",
  GREEN: "Green", BROWN: "Brown", BEIGE: "Beige", GOLD: "Gold" };
const STAGES = ["Booked", "On the way", "Arrived", "In ride", "Done"];

export function carWords(r: LiveRide): string {
  const v = r.driver_card?.vehicle;
  if (!v && r.driver_card?.vehicle_unavailable) return tr("Car not recorded for this trip");
  if (!v) return VEHICLE_NAMES[r.vehicle] ?? "Sedan";
  return [COLOR_NAMES[v.color], v.model_year, v.make, v.model].filter(Boolean).join(" ");
}
const plateOf = (r: LiveRide) => r.driver_card?.vehicle?.plate ?? r.pickup_identity?.sample_plate ?? "";
function ratingWords(card?: Card_): string {
  if (!card) return "";
  if (card.rating) return `★ ${card.rating.toFixed(1)}`;
  return card.trips_completed ? count(card.trips_completed, "trip") : tr("New on RideGuru");
}
function initials(label?: string) {
  return niceName(label).split(" ").map((w) => w[0]).join("").slice(0, 2).toUpperCase();
}
function Face({ r }: { r: LiveRide }) {
  return (
    <View style={{ width: 46, height: 46, borderRadius: 23, backgroundColor: C.raised, alignItems: "center", justifyContent: "center",
      borderWidth: 2, borderColor: C.glowB }}>
      <Text style={{ color: C.white, fontWeight: "800" }}>{initials(r.driver)}</Text>
    </View>
  );
}
const stageIndex = (r: LiveRide) => r.status === "COMPLETED" ? 4 : r.status === "IN_PROGRESS" ? 3
  : r.driver_stage === "ARRIVED" ? 2 : r.driver_stage === "EN_ROUTE" ? 1 : 0;

export function LiveHero({ r }: { r: LiveRide }) {
  const name = niceName(r.driver);
  const title = r.status === "IN_PROGRESS" ? (r.dropoff_eta_min ? `${tr("Arriving at ")}${ends(r)[1]}${tr(" in ")}${r.dropoff_eta_min} min` : tr("On your way to ") + ends(r)[1])
    : r.driver_stage === "ARRIVED" ? name + tr(" has arrived")
    : r.driver_stage === "EN_ROUTE" && r.pickup_eta_status === "DELAYED" ? name + tr(" is running late. No arrival time yet")
    : r.driver_stage === "EN_ROUTE" ? (r.pickup_eta_min ? `${tr("Driver arriving in ")}${r.pickup_eta_min} min` : name + tr(" is on the way"))
    : tr("Ride confirmed · pickup ") + clock(r.pickup_at);
  return (
    <View testID="live-hero" style={{ flexDirection: "row", gap: 12, alignItems: "center", padding: 12, borderRadius: 18,
      backgroundColor: "rgba(24,34,58,0.85)", borderWidth: 1, borderColor: "rgba(148,163,255,0.25)" }}>
      <Face r={r} />
      <View style={{ flexShrink: 1, gap: 2 }}>
        <Text style={{ color: C.white, fontWeight: "800", fontSize: 18 }}>{title}</Text>
        <Muted small>{`${name} · ${carWords(r)} · ${ratingWords(r.driver_card)}`}</Muted>
      </View>
    </View>
  );
}

export function LiveSteps({ r }: { r: LiveRide }) {
  const at = stageIndex(r);
  const times = [clock(r.pickup_at), r.pickup_eta_min ? `${r.pickup_eta_min} min` : "", r.driver_stage === "ARRIVED" ? tr("now") : "",
    r.dropoff_eta_min ? `${r.dropoff_eta_min} min` : "", r.completed_at ? clock(r.completed_at) : ""];
  return (
    <View accessibilityLabel={tr("Trip progress")} style={{ paddingTop: 4 }}>
      <View style={{ position: "absolute", left: "10%", right: "10%", top: 13, height: 4, borderRadius: 2, backgroundColor: C.line }} />
      <View style={{ position: "absolute", left: "10%", width: `${at * 20}%`, top: 13, height: 4, borderRadius: 2, backgroundColor: C.glowB }} />
      <Row style={{ justifyContent: "space-between" }}>
        {STAGES.map((st, i) => (
          <View key={st} style={{ flex: 1, alignItems: "center", gap: 4 }} accessibilityState={{ selected: i === at }}>
            <View style={{ width: 22, height: 22, borderRadius: 11, borderWidth: 3,
              borderColor: i < at ? C.glowA : i === at ? C.glowB : C.line,
              backgroundColor: i < at ? C.glowA : i === at ? C.white : C.surface }} />
            <Text style={{ fontSize: 11, color: i === at ? C.white : C.muted, fontWeight: i === at ? "700" : "500", textAlign: "center" }}>{st}</Text>
            {times[i] && i >= at ? <Text style={{ fontSize: 10, color: C.muted }}>{times[i]}</Text> : null}
          </View>
        ))}
      </Row>
    </View>
  );
}

export function DriverRow({ r }: { r: LiveRide }) {
  return (
    <View style={{ gap: 8, padding: 12, borderRadius: 16, backgroundColor: C.surface2, borderWidth: 1, borderColor: C.line }}>
      <Row style={{ justifyContent: "space-between" }}>
        <Row style={{ flexShrink: 1, gap: 12 }}>
          <Face r={r} />
          <View style={{ flexShrink: 1 }}>
            <Text style={{ color: C.ink, fontWeight: "700" }}>{niceName(r.driver)}</Text>
            <Muted small>{carWords(r)}</Muted>
            <Muted small>{ratingWords(r.driver_card)}</Muted>
          </View>
        </Row>
        {plateOf(r) ? (
          <Text testID="plate" style={{ color: C.white, fontWeight: "800", letterSpacing: 1.5, paddingHorizontal: 10, paddingVertical: 6,
            borderRadius: 10, borderWidth: 1, borderColor: C.line, backgroundColor: "#0b1020" }}>{plateOf(r)}</Text>
        ) : null}
      </Row>
      <Muted small>Check the plate before you get in. Test data: not a real car.</Muted>
    </View>
  );
}

function Pill({ label, on, onPress }: { label: string; on: boolean; onPress: () => void }) {
  return (
    <Pressable accessibilityRole="button" accessibilityState={{ selected: on }} accessibilityLabel={tr(label)} onPress={onPress}
      style={{ minHeight: 40, paddingHorizontal: 16, borderRadius: 20, justifyContent: "center", borderWidth: 1,
        borderColor: on ? C.glowA : C.line, backgroundColor: on ? "rgba(56,189,248,0.15)" : C.surface }}>
      <Text style={{ color: on ? C.white : C.ink, fontWeight: "600" }}>{label}</Text>
    </Pressable>
  );
}

/** Trip complete: total, where the money went, stars, quick tip, what went well, Done. */
export function DoneCard({ r, rated, onDone }: { r: LiveRide; rated: boolean; onDone: () => void }) {
  const { api, toast, refresh } = useApp();
  const [stars, setStars] = useState(0);
  const [tags, setTags] = useState<string[]>([]);
  const [tip, setTip] = useState<number | "custom" | null>(null);
  const [custom, setCustom] = useState("");
  const [busy, setBusy] = useState(false);
  const p = r.locked_pricing;
  const tipped = r.tip?.amount_cents ?? 0;
  const total = (p?.total_cents ?? 0) + tipped + extraTotal(r);
  const canTip = !!p && !r.tip && !!r.completed_at && Date.now() - Date.parse(r.completed_at) < 24 * 3600000;
  const presets = p ? [...new Set([15, 20, 25].map((pc) => Math.max(100, Math.round((p.total_cents * pc) / 10000) * 100)))] : [];
  const line = (label: string, cents?: number) => cents ? (
    <Row key={label} style={{ justifyContent: "space-between" }}><Muted>{tr(label)}</Muted><Text style={{ color: C.ink, fontWeight: "700" }}>{money(cents)}</Text></Row>
  ) : null;
  const done = async () => {
    setBusy(true);
    try {
      if (!rated && tip) {
        const cents = tip === "custom" ? Math.round(Number(custom)) * 100 : tip;
        if (!Number.isInteger(cents / 100) || cents < 100 || cents > 20000) throw new Error(tr("Enter a whole-dollar tip from $1 to $200."));
        await api.post("/requests/{id}/tip", { amount_cents: cents, expected_version: r.version }, { id: r.id, action: "tip:" + r.id + ":" + r.version });
      }
      if (!rated && stars) await api.post("/requests/{id}/feedback", { rating: stars, tags }, { id: r.id, action: "feedback:" + r.id });
      toast(stars ? "Thanks. Your rating was recorded." : tip ? "Thanks! See you next time." : "Saved in your past trips.");
      onDone();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
      refresh();
    }
  };
  return (
    <Card highlight>
      <Row style={{ justifyContent: "space-between" }}><Text style={{ color: C.ink, fontWeight: "800" }}>Trip complete</Text><Chip ok>Completed</Chip></Row>
      <Muted small>{when(r.completed_at ?? r.pickup_at)}</Muted>
      {p ? <Text testID="done-total" style={{ textAlign: "center", fontSize: 40, fontWeight: "800", color: C.white }}>{money(total)} <Text style={{ fontSize: 16, color: C.muted }}>total</Text></Text> : null}
      <TripMap from={ends(r)[0]} to={ends(r)[1]} marks={{ shape: (r.route_shape as [number, number][] | undefined) ?? null }} />
      <Muted small>{`${routeText(r)} · ${niceName(r.driver)} · ${carWords(r)}`}</Muted>
      <JourneyLine r={r} />
      <TripProfileBox r={r} />
      {p ? (
        <View style={{ gap: 6 }}>
          {line(p.collection === "IN_APP" ? "Driver's fare" : "Driver keeps all", p.driver_fare_cents)}
          {line("Platform fee", p.operating_fee_cents)}
          {line("Trip insurance", p.insurance_cents)}
          {line("Airport fee", p.external_fee_cents)}
          {line("Card processing", p.estimated_processing_cents ?? 0)}
          {line("Tip (all to your driver)", tipped)}
          {extrasLines(r).map(([label, cents]) => <React.Fragment key={label}>{line(label, cents)}</React.Fragment>)}
          <Row style={{ justifyContent: "space-between", borderTopWidth: 1, borderColor: C.line, paddingTop: 8 }}>
            <Text style={{ color: C.ink, fontWeight: "800" }}>Total</Text><Text style={{ color: C.ink, fontWeight: "800" }}>{money(total)}</Text>
          </Row>
        </View>
      ) : null}
      <RiderPay r={r} />
      {rated ? <Banner kind="ok">Thanks for rating your ride.</Banner> : (
        <View style={{ gap: 10 }}>
          <Text style={{ color: C.ink, fontWeight: "700" }}>Rate your ride</Text>
          <Row style={{ justifyContent: "center", gap: 10 }}>
            {[1, 2, 3, 4, 5].map((n) => (
              <Pressable key={n} testID={"star-" + n} accessibilityRole="button" accessibilityLabel={n + (n === 1 ? " star" : " stars")}
                accessibilityState={{ selected: stars === n }} onPress={() => setStars(n)}>
                <Text style={{ fontSize: 38, color: n <= stars ? "#fbbf24" : "#2b3550" }}>★</Text>
              </Pressable>
            ))}
          </Row>
          <Muted small>Private: your driver sees only their average.</Muted>
          {canTip ? (
            <View style={{ gap: 8 }}>
              <Text style={{ color: C.ink, fontWeight: "700" }}>Quick tip</Text>
              <Row style={{ flexWrap: "wrap", gap: 8 }}>
                {presets.map((c) => <Pill key={c} label={money(c)} on={tip === c} onPress={() => setTip(tip === c ? null : c)} />)}
                <Pill label="Custom" on={tip === "custom"} onPress={() => setTip("custom")} />
              </Row>
              {tip === "custom" ? <TextInput accessibilityLabel={tr("Custom tip in dollars")} keyboardType="number-pad" placeholder={tr("Custom $")}
                value={custom} onChangeText={setCustom} style={[s.input, { width: 120 }]} /> : null}
              <Muted small>Optional. Your driver gets all of it.</Muted>
            </View>
          ) : null}
          <Text style={{ color: C.ink, fontWeight: "700" }}>What went well?</Text>
          <Row style={{ flexWrap: "wrap", gap: 8 }}>
            {HELP.feedback.passenger.map((t) => <Pill key={t} label={HELP_NAMES[t]} on={tags.includes(t)}
              onPress={() => setTags(tags.includes(t) ? tags.filter((x) => x !== t) : tags.length < 3 ? [...tags, t] : tags)} />)}
          </Row>
        </View>
      )}
      <Button testID={"done-" + r.id} label={busy ? "Saving…" : "Done"} disabled={busy} onPress={done} />
      <Row style={{ justifyContent: "center" }}>
        <ReceiptButton r={r} />
        <HelpButton r={r} compact />
      </Row>
      <BlockDriverButton r={r} />
    </Card>
  );
}

// Heads-up when the driver is close and when they arrive (web: liveAlerts). Once per driver on a ride.
const alerted = new Set<string>();
const NEAR_MIN = 2;
export function useLiveAlerts(r: LiveRide) {
  const { toast } = useApp();
  React.useEffect(() => {
    if (r.status !== "ASSIGNED") return;
    const fire = (kind: string, text: string) => {
      const key = r.id + ":" + (r.driver || "") + ":" + kind;
      if (alerted.has(key)) return;
      alerted.add(key);
      toast(text);
    };
    const plate = plateOf(r) ? " · " + plateOf(r) : "";
    if (r.driver_stage === "EN_ROUTE" && r.pickup_eta_min && r.pickup_eta_min <= NEAR_MIN) fire("near", `Your driver is ${r.pickup_eta_min} min away. Head to the pickup.`);
    if (r.driver_stage === "ARRIVED") fire("here", "Your driver has arrived. Look for " + carWords(r) + plate + ".");
  }, [r.id, r.driver, r.status, r.driver_stage, r.pickup_eta_min]);
}

/** The driver is at the pickup: which car to look for, and tell them you're coming (web: arrivedBlock). */
export function ArrivedBox({ r }: { r: LiveRide & { rider_ready?: { state: string } } }) {
  const { api, toast, refresh } = useApp();
  if (r.status !== "ASSIGNED" || r.driver_stage !== "ARRIVED") return null;
  const now = r.rider_ready?.state;
  const say = (state: "COMING_OUT" | "AT_CAR", label: string) => (
    <Button kind={now === state ? "primary" : "ghost"} testID={"ready-" + state} label={label} disabled={now === state}
      onPress={async () => {
        try {
          await api.post("/requests/{id}/rider-ready", { state }, { id: r.id, action: "ready:" + r.id + ":" + state });
          toast(state === "AT_CAR" ? "Your driver knows you're at the car." : "Your driver knows you're coming.");
        } catch (e) { toast((e as Error).message, true); }
        refresh();
      }} />
  );
  return (
    <Banner kind="ok">
      <View style={{ gap: 8 }}>
        <Text style={{ color: C.ink, fontWeight: "700" }}>{"Your driver is here. Look for " + carWords(r) + (plateOf(r) ? " · " + plateOf(r) : "") + "."}</Text>
        {now ? <Muted small>{now === "AT_CAR" ? "You told your driver you're at the car." : "You told your driver you're coming out."}</Muted> : null}
        <Row style={{ gap: 8, flexWrap: "wrap" }}>{say("COMING_OUT", "I'm coming out")}{say("AT_CAR", "I'm at the car")}</Row>
      </View>
    </Banner>
  );
}
