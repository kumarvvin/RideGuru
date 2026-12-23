// SPDX-License-Identifier: AGPL-3.0-only
import { STAGING } from "../staging";
// Driver screens: going online and offering (Today), running a trip (Rides), and Earnings.
import { TollsBox } from "./Extras";
import { DriverNote, DropoffAsk } from "./PickupNote";
import { SosBanner } from "./Emergency";
import React, { useState } from "react";
import { Linking, Platform, Pressable, TextInput, View } from "react-native";
import type { Availability, Invitation, Ride } from "../api/client";
import { useAct, useApp, useLoad } from "../app-context";
import { DATA, VEHICLE_NAMES, WHEELCHAIR_VEHICLES, clock, count, ends, miles, money, niceName, routeText, when } from "../format";
import { Banner, Button, C, Card, Chip, Choices, Empty, H1, H2, Muted, Row, Segmented, Stepper, s, Text } from "../ui";
import { Needs } from "./Trips";
import { HelpButton, RateButton } from "./Help";
import { ReturnPanel } from "./Return";
import { FlashDriver } from "./Flash";
import { TripTracker } from "./Tracking";
import { ContactBox } from "./Contact";
import { EarningsRate, NetBox, StatementCard } from "./Economics";
import { SharedTripCard } from "./Sharing";
import type { components } from "../api/schema";
import { CollectionsCard, DriverPay, PaySettingsCard, useDirectMethods } from "./Pay";
import { DriverTip } from "./Tip";
import { VerificationCard, useVerification } from "./Verify";
import { CarsCard } from "./Cars";
import { DriverFlight, FlightLine } from "./Flight";
import { deviceKind, navApps, navDest, navUrl, savedNav, saveNav, type NavApp } from "../navigate";

type Onboarding = { status: string; vehicle?: string; version?: number };

/** Signed-in drivers must be approved (with test documents) before going online. */
function useApproval() {
  const { api, conn } = useApp();
  const { data } = useLoad(() => (conn.mode === "pilot" ? api.get<Onboarding>("/onboarding") : Promise.resolve({ status: "APPROVED" })));
  return data;
}

function OnboardingCard({ status }: { status: Onboarding }) {
  const { api } = useApp();
  const act = useAct();
  const [vehicle, setVehicle] = useState("SEDAN");
  const [child, setChild] = useState(0);
  const [wheelchair, setWheelchair] = useState(false);
  if (status.status === "PENDING") {
    return <Card><H2>Application sent</H2><Muted>A reviewer checks your test documents. You can go online once approved.</Muted></Card>;
  }
  return (
    <Card>
      <H2>Become a test driver</H2>
      {status.status === "REJECTED" ? <Banner kind="warn">Your last application wasn't approved. You can send it again.</Banner> : null}
      <Muted>Submit the sample test documents and your test vehicle. Never upload real documents.</Muted>
      <Choices label="Test vehicle" value={vehicle} onChange={(v) => { setVehicle(v); if (!WHEELCHAIR_VEHICLES.includes(v)) setWheelchair(false); }}
        options={Object.keys(DATA.capacity).map((v) => [v, VEHICLE_NAMES[v]] as [string, string])} />
      <Stepper label="Child seats" value={child} min={0} max={2} unit={["child seat", "child seats"]} onChange={setChild} />
      {WHEELCHAIR_VEHICLES.includes(vehicle) ? (
        <Segmented label="Wheelchair accessible" value={wheelchair ? "yes" : "no"} onChange={(v) => setWheelchair(v === "yes")}
          options={[["no", "Not accessible"], ["yes", "Wheelchair accessible"]]} />
      ) : null}
      <Button label="Submit test documents" onPress={act(() => api.post("/onboarding", {
        fixture: "VALID_TEST_DOCUMENTS", vehicle, child_seats: child, wheelchair_accessible: wheelchair,
      }, { action: "onboard:" + (status.version ?? 0) }), "Submitted. You can drive once a reviewer approves.")} />
    </Card>
  );
}

function AvailabilityCard() {
  const { api } = useApp();
  const act = useAct();
  const { data: a } = useLoad(() => api.get<Availability>("/availability"));
  if (!a) return null;
  const on = a.available && a.effective !== false;
  return (
    <Card style={on ? { backgroundColor: "#0f2a22", borderColor: "rgba(16,185,129,0.45)", shadowColor: C.emerald, shadowOpacity: 0.3, shadowRadius: 14, shadowOffset: { width: 0, height: 0 } } : undefined}>
      <Row style={{ justifyContent: "space-between" }}>
        <View style={{ flexShrink: 1 }}>
          <Text style={{ fontSize: 18, fontWeight: "800", color: C.ink }}>{on ? "You're available" : "You're offline"}</Text>
          <Muted small>{on && a.until ? "Until " + when(a.until) : "Go online to get ride invitations."}</Muted>
        </View>
        <Button kind={on ? "ghost" : "accent"} label={on ? "Go offline" : "Go online"} onPress={act(() => api.post("/availability", {
          expected_version: a.version, available: !on, until: on ? null : new Date(Date.now() + 12 * 3600000).toISOString(),
        }, { action: "availability" }), on ? "You're offline. No new invitations." : "You're available for the next 12 hours.")} />
      </Row>
    </Card>
  );
}

// A bar that runs down until the invitation expires, measured from when this phone first saw it.
const firstSeen: Record<string, number> = {};
function ExpiryBar({ i }: { i: Invitation }) {
  const end = Date.parse(i.expires_at), now = Date.now();
  const first = (firstSeen[i.invitation_id] ??= now);
  const left = Math.max(0, end - now), share = Math.min(1, left / Math.max(1, end - first));
  return (
    <View testID="expiry-bar" style={{ height: 4, borderRadius: 2, backgroundColor: "rgba(245,166,35,0.14)", overflow: "hidden" }}>
      <View style={{ height: 4, width: `${(share * 100).toFixed(1)}%` as `${number}%`, backgroundColor: C.accent, borderRadius: 2 }} />
    </View>
  );
}

/** A big keypad for entering the rider's PIN with a thumb at the curb. */
function PinPad({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "clear", "0", "del"];
  return (
    <View accessibilityLabel="PIN keypad" style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
      {keys.map((k) => (
        <Pressable key={k} testID={"pin-key-" + k} accessibilityRole="button"
          accessibilityLabel={k === "del" ? "Delete digit" : k === "clear" ? "Clear PIN" : k}
          onPress={() => onChange(k === "del" ? value.slice(0, -1) : k === "clear" ? "" : (value + k).slice(0, 6))}
          style={({ pressed }) => ({ flexBasis: "30%", flexGrow: 1, minHeight: 54, borderRadius: 14, alignItems: "center", justifyContent: "center",
            backgroundColor: pressed ? C.raised : C.surface2, borderWidth: 1, borderColor: "rgba(255,255,255,0.08)", transform: [{ scale: pressed ? 0.97 : 1 }] })}>
          <Text style={{ color: k.length > 1 ? C.muted : C.ink, fontSize: k.length > 1 ? 18 : 22, fontWeight: "700", fontVariant: ["tabular-nums"] }}>
            {k === "del" ? "⌫" : k === "clear" ? "C" : k}</Text>
        </Pressable>
      ))}
    </View>
  );
}

function InvitationCard({ i }: { i: Invitation }) {
  const { api } = useApp();
  const act = useAct();
  const [fare, setFare] = useState("");
  const [sent, setSent] = useState<{ cents: number; status: string } | null>(null);
  const own = i.my_offer;
  const send = async (cents: number) => {
    const o = await api.post<{ status: string }>("/invitations/{id}/bid", { driver_fare_cents: cents },
      { id: i.invitation_id, action: "bid:" + i.invitation_id + ":" + cents });
    setSent({ cents, status: o.status });
  };
  const mine = own ? (["REJECTED", "WITHDRAWN"].includes(own.status) ? null : { cents: own.driver_fare_cents, status: own.status }) : sent;
  const withdraw = async () => {
    await api.post("/invitations/{id}/withdraw", {}, { id: i.invitation_id, action: "withdraw:" + i.invitation_id + ":" + Date.now() });
    setSent(null);
  };
  return (
    <Card>
      <ExpiryBar i={i} />
      <Row style={{ justifyContent: "space-between" }}>
        <H2>{routeText(i)}</H2>
        <Text style={{ color: "#fbbf24", fontWeight: "700", fontVariant: ["tabular-nums"] }}>Expires {clock(i.expires_at)}</Text>
      </Row>
      <Muted small>Pickup {when(i.pickup_window_start)} – {clock(i.pickup_window_end)}</Muted>
      <Row>
        {i.distance_miles10 ? <Text style={{ color: C.ink }}>{miles(i.distance_miles10)}</Text> : null}
        <Text style={{ color: C.ink }}>· {count(i.seats, "rider")} · {count(i.bags, "bag")}</Text>
      </Row>
      <Needs r={i} />
      <FlightLine flight={i.flight} />
      {i.collection ? <Row><Chip icon={i.collection === "DIRECT" ? "cash" : "card"}>{i.collection === "DIRECT" ? "Rider pays you directly" : "Paid in the app · 5% fee"}</Chip></Row> : null}
      {i.connection ? <Banner kind="ok">{i.connection === "RETURN" ? "Return opportunity · back to your previous pickup area" : "Pickup in your previous drop-off area"}</Banner> : null}
      {i.replacement_driver_fare_cents !== undefined ? (
        <>
          <Banner>Another driver had to cancel. Take this ride at the agreed price.</Banner>
          <Button label={"Take ride for " + money(i.replacement_driver_fare_cents)} onPress={act(() => api.post("/invitations/{id}/replacement",
            { expected_version: i.expected_version, driver_fare_cents: i.replacement_driver_fare_cents },
            { id: i.invitation_id, action: "replace:" + i.invitation_id }), "Ride added to your schedule.")} />
        </>
      ) : mine ? (
        <>
          <Banner>Your offer: {money(mine.cents)} · {mine.status === "REVIEW_REQUIRED" ? "being reviewed" : "waiting for the rider"}</Banner>
          <Button kind="ghost" label="Withdraw offer" onPress={act(withdraw, "Offer withdrawn. You can send a new one while the invitation is open.")} />
        </>
      ) : (
        <>
          {own?.status === "WITHDRAWN" ? <Banner>You withdrew your offer of {money(own.driver_fare_cents)}. You can send a new one.</Banner> : null}
          {own?.status === "REJECTED" ? <Banner kind="warn">Your offer of {money(own.driver_fare_cents)} wasn't approved in review. You can send a new one.</Banner> : null}
          {i.fare_steps_cents && i.suggested_fare_cents !== undefined ? (
            <>
              <NetBox i={i} fare={Math.round(Number(fare) * 100) || undefined} />
              <Text style={{ fontWeight: "700", color: C.ink }}>Suggested fare {money(i.suggested_fare_cents)}. You keep all of it.</Text>
              <Row>
                {i.fare_steps_cents.map((cents, n) => (
                  <View key={cents} style={{ flexBasis: "47%", flexGrow: 1 }}>
                    <Button kind={n ? "ghost" : "primary"} label={["Suggested", "+10%", "+20%", "+30%"][n] + " " + money(cents)}
                      onPress={act(() => send(cents), "Offer sent.")} />
                  </View>
                ))}
              </Row>
            </>
          ) : null}
          <Text style={s.label}>{i.fare_steps_cents ? "Or another amount" : "Your price (you keep all of it)"}</Text>
          <Row>
            <TextInput accessibilityLabel={"Your price for " + routeText(i)} testID={"fare-" + i.invitation_id} value={fare} onChangeText={setFare}
              keyboardType="decimal-pad" placeholder="0.00" placeholderTextColor={C.muted} style={[s.input, { flex: 1 }]} />
            <Button label="Send offer" onPress={act(async () => {
              const dollars = Number(fare);
              if (!fare || !(dollars > 0) || dollars > 1000) throw new Error("Enter a price between $1 and $1,000.");
              const cents = Math.round(dollars * 100);
              if (i.max_fare_cents !== undefined && cents > i.max_fare_cents) throw new Error("The most you can ask is " + money(i.max_fare_cents) + ".");
              await send(cents);
            }, "Offer sent.")} />
          </Row>
          <Muted small>The rider sees your price plus trip insurance, airport and card costs, passed through at cost.</Muted>
        </>
      )}
    </Card>
  );
}

type DriverDay = components["schemas"]["DriverToday"];
type DayRide = components["schemas"]["DayRide"];
const placeWord = (a: string) => (a === "IAH" ? "IAH Airport" : a === "HOU" ? "Hobby Airport" : a);

/** The driver's day at a glance (#128): real figures only; a leave-by time only when it can be worked out. */
function DayCard() {
  const { api } = useApp();
  const { data: t } = useLoad(() => api.get<DriverDay>("/driver/today"));
  if (!t) return null;
  const e = t.earnings;
  const nxt = t.next_pickup;
  const mins = nxt?.leave_at ? Math.ceil((new Date(nxt.leave_at).getTime() - Date.now()) / 60000) : null;
  const leave = mins === null ? "Allow time to get there: there's no earlier ride to plan from" : mins > 0 ? "Leave in " + count(mins, "minute") : "Leave now";
  const stateWord = (x: DayRide) => (x.state === "OFFER_SENT" ? "Offer sent · rider decides by " + clock(x.offer_expires_at ?? x.pickup_at) : x.status === "IN_PROGRESS" ? "On the trip" : "Confirmed");
  const tile = { flex: 1, padding: 14, borderRadius: 18, backgroundColor: C.surface, borderWidth: 1, borderColor: C.line, gap: 4 } as const;
  return (
    <View style={{ gap: 12 }} testID="day-card">
      {t.online.effective ? null : <Banner kind="warn">{t.online.reasons.join(" · ")}</Banner>}
      <Row style={{ gap: 10 }}>
        <View style={tile}><Muted small>Today's net (paid)</Muted><Text testID="day-net" style={{ fontSize: 28, fontWeight: "800", color: C.ok }}>{money(e.net_cents)}</Text>
          {e.pending_trips ? <Muted small>{money(e.receivable_cents) + " waiting for payment"}</Muted> : null}</View>
        <View style={tile}><Muted small>Today's rides</Muted><Text testID="day-rides" style={{ fontSize: 28, fontWeight: "800", color: C.ink }}>{t.rides.done} / {t.rides.booked}</Text>
          <Muted small>{"done / booked" + (t.rides.max ? " · limit " + t.rides.max : "")}</Muted></View>
      </Row>
      {nxt ? (
        <Card>
          <Row style={{ justifyContent: "space-between" }}><Chip>Next pickup</Chip><Muted>{clock(nxt.pickup_at)}</Muted></Row>
          <H2>{placeWord(nxt.from_area) + " → " + placeWord(nxt.to_area)}</H2>
          <Row style={{ justifyContent: "space-between" }}>
            <Muted>{[nxt.distance_miles10 ? miles(nxt.distance_miles10) : "", nxt.duration_min ? nxt.duration_min + " min" : ""].filter(Boolean).join(" · ")}</Muted>
            {nxt.driver_take_cents != null ? <Text style={{ fontWeight: "800", color: C.ink }}>{money(nxt.driver_take_cents)}</Text> : null}
          </Row>
          <Banner>{leave}</Banner>
        </Card>
      ) : <Empty>No booked pickups yet.</Empty>}
      {t.schedule.length ? (
        <Card>
          <H2>Next 24 hours</H2>
          {t.schedule.map((x) => (
            <Row key={x.ride_id + (x.state ?? "")} style={{ gap: 12, alignItems: "flex-start" }}>
              <Text style={{ width: 76, fontWeight: "700", color: C.ink }}>{clock(x.pickup_at)}</Text>
              <View style={{ flex: 1, gap: 2 }}>
                <Text style={{ fontWeight: "700", color: C.ink }}>{placeWord(x.from_area) + " → " + placeWord(x.to_area)}</Text>
                <Muted small>{stateWord(x)}</Muted>
                {x.conflict ? <Chip warn>Schedule clash: check timings</Chip> : null}
              </View>
            </Row>
          ))}
        </Card>
      ) : null}
    </View>
  );
}

export function TodayScreen() {
  const { api, conn } = useApp();
  const approval = useApproval();
  const verification = useVerification();
  const { data: invites, error } = useLoad(() => api.get<Invitation[]>("/invitations"));
  const { data: shared } = useLoad(() => (conn.mode === "pilot" ? Promise.resolve([]) : api.get<components["schemas"]["SharedTrip"][]>("/shared-trips")), [conn.mode]);
  if (approval && approval.status !== "APPROVED") return <View style={{ gap: 16 }}><H1>Today</H1><OnboardingCard status={approval} /></View>;
  if (verification && verification.status !== "ACTIVE") return <View style={{ gap: 16 }}><H1>Get verified to drive</H1><VerificationCard v={verification} /></View>;
  const list = [...(invites ?? [])].sort((a, b) => Number(b.replacement_driver_fare_cents !== undefined) - Number(a.replacement_driver_fare_cents !== undefined));
  return (
    <View style={{ gap: 16 }}>
      <H1>Today</H1>
      <DayCard />
      {verification && (verification.reminders ?? []).length ? <VerificationCard v={verification} /> : null}
      <AvailabilityCard />
      <CarsCard />
      {conn.mode === "pilot" ? null : <PaySettingsCard />}
      {error ? <Banner kind="warn">{error}</Banner> : null}
      <H2>Ride invitations</H2>
      {(shared ?? []).map((t) => <SharedTripCard key={t.shared_trip_id} t={t} />)}
      {invites && !list.length && !(shared ?? []).length ? <Empty>No invitations right now. Stay online and they'll appear here.</Empty> : null}
      {list.map((i) => <InvitationCard key={i.invitation_id} i={i} />)}
    </View>
  );
}

/** Hand the destination to the driver's own maps app; the choice is remembered per driver. */
function NavigateWith({ r }: { r: Ride }) {
  const { conn, toast } = useApp();
  const driver = conn.mode === "pilot" ? conn.session?.account.id ?? "" : conn.actor;
  const device = deviceKind(Platform.OS, (globalThis.navigator as Navigator | undefined)?.userAgent ?? "");
  const [app, setApp] = useState<NavApp>(() => savedNav(driver, device));
  const apps = navApps(device);
  const name = apps.find((a) => a.id === app)?.name ?? "Google Maps";
  const choose = (v: NavApp) => { saveNav(driver, v); setApp(v); };
  if (STAGING) return null;
  return (
    <View style={{ gap: 8 }}>
      <Button kind="ghost" testID={"navigate-" + r.id} label={"Navigate with " + name}
        onPress={() => { Linking.openURL(navUrl(app, navDest(r))).catch(() => toast(name + " isn't installed on this phone. Choose another app.", true)); }} />
      <Choices label="Navigate with" value={app} onChange={choose} options={apps.map((a) => [a.id, a.name] as [NavApp, string])} />
    </View>
  );
}

function NextStep({ r }: { r: Ride }) {
  const { api } = useApp();
  const act = useAct();
  const [pin, setPin] = useState("");
  const step = (stage: string, done: string) => act(() => api.post("/requests/{id}/driver-stage", { expected_version: r.version, stage },
    { id: r.id, action: "stage:" + stage + ":" + r.id + ":" + r.version }), done);
  if (r.pickup_change_pending) {
    return (
      <View style={{ gap: 8 }}>
        <Banner kind="warn">The rider's pickup moved to {when(r.pickup_at)}. Confirm you can still make it.</Banner>
        <Button label={"I can make " + clock(r.pickup_at)} onPress={act(() => api.post("/requests/{id}/ack-pickup", { expected_version: r.version },
          { id: r.id, action: "ack-pickup:" + r.id + ":" + r.version }), "Thanks. The rider knows you're coming.")} />
      </View>
    );
  }
  if (r.status === "IN_PROGRESS") {
    return <Button label="Complete trip" onPress={act(() => api.post("/requests/{id}/complete", { expected_version: r.version },
      { id: r.id, action: "complete:" + r.id }), "Trip complete. Nice work.")} />;
  }
  if (r.driver_stage === "EN_ROUTE") return <Button label="I've arrived" onPress={step("ARRIVED", "The rider has been told you're here.")} />;
  if (r.driver_stage !== "ARRIVED") return <Button label="Start driving to pickup" onPress={step("EN_ROUTE", "The rider can see you're on the way.")} />;
  const due = new Date(r.pickup_at).getTime() <= Date.now();
  return (
    <View style={{ gap: 8 }}>
      {r.rider_ready ? <Banner kind="ok">{r.rider_ready.state === "AT_CAR" ? "Your rider says they're at the car." : "Your rider is coming out."}</Banner> : null}
      <Muted>Ask the rider for the 6-digit PIN on their phone.</Muted>
      {due ? null : <Banner>You're early. You can start the trip at {clock(r.pickup_at)}.</Banner>}
      <TextInput accessibilityLabel="Rider's PIN" testID={"pin-" + r.id} value={pin} onChangeText={(t) => setPin(t.replace(/\D/g, "").slice(0, 6))}
        keyboardType="number-pad" placeholder="••••••" placeholderTextColor={C.muted} style={[s.input, { fontSize: 26, letterSpacing: 8, textAlign: "center", fontWeight: "800", borderColor: C.glowB }]} />
      <PinPad value={pin} onChange={setPin} />
      <Button label={due ? "Start trip" : "Start trip at " + clock(r.pickup_at)} disabled={!due || pin.length !== 6}
        onPress={act(() => api.post("/requests/{id}/start", { expected_version: r.version, pin }, { id: r.id, action: "start:" + r.id }), "Trip started.")} />
    </View>
  );
}

export function RidesScreen() {
  const { api, conn } = useApp();
  const methods = useDirectMethods(conn.mode !== "pilot");
  const { data, error } = useLoad(() => api.get<Ride[]>("/assignments"));
  const { data: anchors } = useLoad(() => api.get<components["schemas"]["ReturnAnchor"][]>("/return-anchors"));
  const rides = [...(data ?? [])].sort((a, b) => a.pickup_at.localeCompare(b.pickup_at));
  return (
    <View style={{ gap: 16 }}>
      <H1>Your rides</H1>
      {error ? <Banner kind="warn">{error}</Banner> : null}
      {data && !rides.length ? <Empty>No accepted rides yet. Offers riders accept show up here.</Empty> : null}
      {rides.map((r, idx) => (
        <Card key={r.id} highlight={idx === 0}>
          <H2>{ends(r)[0]} pickup · {when(r.pickup_at)}</H2>
          <Muted>{routeText(r)} · {count(r.seats, "rider")} · {count(r.bags, "bag")}</Muted>
          <SosBanner r={r} />
          <TollsBox r={r} driver />
          <DriverNote r={r} />
          <DropoffAsk r={r} />
          {idx === 0 || r.status === "IN_PROGRESS" ? <TripTracker r={r} driver /> : null}
          <Needs r={r} />
          {(r.schedule_conflicts ?? []).length ? <Banner kind="warn">This ride may not fit your schedule. Check your times.</Banner> : null}
          {r.sharing?.pickup_order ? <Banner>{`Shared trip · pick up ${["", "1st", "2nd", "3rd"][r.sharing.pickup_order]} of ${r.sharing.riders} · each rider has their own PIN`}</Banner> : null}
          {(r as Ride & { safety_review_required?: boolean }).safety_review_required ? null : <ContactBox r={r} />}
          <DriverPay r={r} methods={methods} />
          <DriverTip r={r} />
          <DriverFlight r={r} />
          <NavigateWith r={r} />
          <NextStep r={r} />
          <HelpButton r={r} />
        </Card>
      ))}
      {(anchors ?? []).length ? <H2>Ride back</H2> : null}
      <FlashDriver anchors={anchors ?? []} />
      {(anchors ?? []).map((a) => <ReturnPanel key={a.id} anchor={a} />)}
    </View>
  );
}

export function EarningsScreen() {
  const { api, conn } = useApp();
  const { data } = useLoad(() => api.get<Ride[]>("/trip-history"));
  const { data: wallet } = useLoad(() => (conn.mode === "pilot" ? api.get<{ available_cents: number; held_cents: number }>("/wallet") : Promise.resolve(null)));
  const { data: rated } = useLoad(() => (conn.mode === "pilot" ? api.get<{ ride_id: string }[]>("/feedback") : Promise.resolve([])));
  const { data: sub } = useLoad(() => api.get<components["schemas"]["Subscription"]>("/subscription"));
  const trips = (data ?? []).filter((t) => t.status === "COMPLETED");
  const methods = useDirectMethods(conn.mode !== "pilot");
  const due = trips.filter((t) => t.locked_pricing?.collection && t.collection_status !== "PAID" && t.collection_status !== "COLLECTED");
  const payout = (t: Ride) => t.locked_pricing?.driver_payout_cents ?? 0;
  const total = trips.reduce((sum, t) => sum + payout(t), 0);
  return (
    <View style={{ gap: 16 }}>
      <H1>Earnings</H1>
      <Card highlight>
        <Muted small>{wallet ? "Ready to pay out (test money)" : "Completed trips (test mode)"}</Muted>
        <Text testID="earnings-total" style={{ fontSize: 30, fontWeight: "800", color: C.ink }}>{money(wallet ? wallet.available_cents : total)}</Text>
        <Muted small>{count(trips.length, "trip")}{wallet ? ` · ${money(wallet.held_cents)} on hold` : ""}</Muted>
      </Card>
      {sub ? (
        <Card>
          <H2>Your RideGuru subscription</H2>
          <Muted>{conn.mode === "pilot" ? "You keep every fare." : "No commission."} {money(sub.per_trip_cents)} per trip, never more than {money(sub.daily_cap_cents)} a day, nothing on days you don't drive.</Muted>
          <Text testID="subscription-today" style={{ color: C.ink }}>{sub.member_since
            ? `${sub.today.free ? `Free until ${sub.free_until}. ` : ""}Today: ${count(sub.today.trips, "trip")}, ${money(sub.today.dues_cents)}. Last 30 days: ${money(sub.last_30_days.dues_cents)} over ${count(sub.last_30_days.days_driven, "day")}.`
            : `Your first ${sub.free_days} days are free, starting with your first trip.`}</Text>
        </Card>
      ) : null}
      {due.length ? <H2>Payment to collect</H2> : null}
      {due.map((t) => (
        <Card key={"due-" + t.id}>
          <Text style={{ fontWeight: "700", color: C.ink }}>{routeText(t)}</Text>
          <DriverPay r={t} methods={methods} />
          <DriverTip r={t} />
        </Card>
      ))}
      {conn.mode === "pilot" ? null : <CollectionsCard />}
      <StatementCard />
      <EarningsRate trips={trips} />
      {trips.map((t) => (
        <Card key={t.id}>
          <Row style={{ justifyContent: "space-between" }}>
            <View style={{ flexShrink: 1 }}><Text style={{ fontWeight: "700", color: C.ink }}>{routeText(t)}</Text><Muted small>{when(t.pickup_at)}</Muted></View>
            <Text style={{ fontWeight: "800", color: C.ink }}>{money(payout(t))}</Text>
          </Row>
          <Row>
            {conn.mode === "pilot" ? ((rated ?? []).some((f) => f.ride_id === t.id) ? <Chip>Rated</Chip> : <RateButton r={t} />) : null}
            <HelpButton r={t} compact />
          </Row>
        </Card>
      ))}
      {data && !trips.length ? <Empty>Completed trips and what you earned will show here.</Empty> : null}
      <Muted small>{niceName(conn.mode === "demo" ? conn.actor : conn.session?.account.username)} · test mode, no real money.</Muted>
    </View>
  );
}
