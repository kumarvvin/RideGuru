// SPDX-License-Identifier: AGPL-3.0-only
// The rider's rides: offers to choose from, the live ride with its PIN, and past rides.
import { TollsBox } from "./Extras";
import { BlockDriverButton } from "./Blocks";
import React, { useState } from "react";
import { TripProfileBox } from "./Travel";
import { DropoffChangeBox, PickupNoteBox } from "./PickupNote";
import { SosBanner } from "./Emergency";
import { BookedBy, GuestCards } from "./Guest";
import { Pressable, View } from "react-native";
import { Icon } from "../icons";
import type { Offer, Ride } from "../api/client";
import { useAct, useApp, useLoad } from "../app-context";
import { STOP_NAMES, VEHICLE_NAMES, clock, count, ends, feeLine, keepsLine, money, niceName, routeText, when } from "../format";
import { Banner, Button, C, Card, Chip, Empty, H1, H2, Muted, Row, Segmented, Text } from "../ui";
import { FlightBox, HelpButton, RateButton, type FlightPlan } from "./Help";
import { TripTracker } from "./Tracking";
import { ContactBox } from "./Contact";
import { ReceiptButton, RescheduleBox, RideAgainBox, ShareTripBox } from "./SelfServe";
import { RiderPay, payLine } from "./Pay";
import { RiderTip } from "./Tip";
import { FlashChips } from "./Flash";
import { SharingBlock } from "./Sharing";
import { MyDriversCard, ProposalCards } from "./Business";
import { RiderFlight } from "./Flight";
import { comfortChips, type Comfort } from "./Comfort";
import { CarReport } from "./Cars";
import { DoneCard, DriverRow, LiveHero, LiveSteps, ArrivedBox, useLiveAlerts } from "./LiveTrip";

const OPEN = ["REQUESTED", "RECOVERY_PENDING"];
type Seg = "ACTIVE" | "UPCOMING" | "PAST";
const SEGS: [Seg, string][] = [["ACTIVE", "Active"], ["UPCOMING", "Upcoming"], ["PAST", "Past"]];
const SOON_MS = 12 * 3600000;
const JUST_FINISHED_MS = 3 * 3600000;
const LIVE = ["ASSIGNED", "IN_PROGRESS"];

export function Needs({ r }: { r: { vehicle?: string; child_seats?: number; wheelchair_accessible?: boolean; stops?: { kind: string; minutes: number }[]; comfort?: Comfort | null } }) {
  return (
    <Row>
      <Chip>{VEHICLE_NAMES[r.vehicle ?? "SEDAN"] ?? r.vehicle}</Chip>
      {r.child_seats ? <Chip warn>{count(r.child_seats, "child seat")}</Chip> : null}
      {r.wheelchair_accessible ? <Chip warn>Wheelchair accessible</Chip> : null}
      {(r.stops ?? []).map((st, i) => <Chip warn key={i}>{STOP_NAMES[st.kind] ?? st.kind} stop · {st.minutes} min</Chip>)}
      {comfortChips(r.comfort)}
    </Row>
  );
}

function OffersCard({ r, plan }: { r: Ride; plan?: FlightPlan }) {
  const { api, conn } = useApp();
  const act = useAct();
  const { data: offers } = useLoad(() => api.get<Offer[]>("/requests/{id}/offers", r.id), [r.id]);
  const list = [...(offers ?? [])].sort((a, b) => a.pricing.total_cents - b.pricing.total_cents);
  const accept = (o: Offer) => conn.mode === "pilot"
    ? api.post("/requests/{id}/checkout", { offer_id: o.offer_id, scenario: "APPROVE_TEST" }, { id: r.id, action: "checkout:" + r.id + ":" + o.offer_id })
    : api.post("/requests/{id}/accept", { offer_id: o.offer_id }, { id: r.id });
  return (
    <Card>
      <H2>Choose your driver</H2>
      <Muted small>{routeText(r)} · {when(r.pickup_at)} · {count(r.seats, "rider")} · {count(r.bags, "bag")}</Muted>
      <BookedBy r={r} />
      <Needs r={r} />
      {r.status === "RECOVERY_PENDING" ? <Banner kind="warn">Your driver had to cancel. We're finding a replacement at the same price.</Banner> : null}
      <FlightBox r={r} plan={plan} />
      <RiderFlight r={r} />
      <SharingBlock r={r} />
      {r.sharing?.status === "MATCHED" ? null : offers === null ? <Muted>Loading offers…</Muted> : list.length === 0 ? (
        <>
          <Empty>{r.dispatch_status === "SUPPORT_REQUIRED" ? "No driver has answered yet. Support has been alerted and will keep looking."
            : r.search_again_available ? `No offers yet. We'll ask drivers again${r.next_search_at ? " around " + clock(r.next_search_at) : " soon"}.`
            : "Drivers near you have been invited. Offers appear here automatically."}</Empty>
          {r.search_again_available ? (
            <Button kind="ghost" label="Ask drivers again now" onPress={act(() => api.post("/requests/{id}/search-again",
              { expected_version: r.version }, { id: r.id, action: "search-again:" + r.id + ":" + r.version }), "Asking nearby drivers again.")} />
          ) : null}
        </>
      ) : (
        <>
          <Banner>{count(list.length, "offer")} so far. Each driver set their own price.</Banner>
          {list.map((o, i) => (
            <Card key={o.offer_id} highlight={i === 0}>
              <Row style={{ justifyContent: "space-between" }}>
                <View>
                  <Text style={{ fontWeight: "700", fontSize: 16, color: C.ink }}>{niceName(o.driver_label)}</Text>
                  <Muted small>Offer valid until {clock(o.expires_at)}</Muted>
                </View>
                <Text style={{ fontWeight: "800", fontSize: 22, color: C.ink }}>{money(o.pricing.total_cents)}</Text>
              </Row>
              <Row>
                {i === 0 ? <Chip ok>Lowest price</Chip> : null}
                {conn.mode === "pilot" ? (o.driver_rating
                  ? <Chip icon="star">{"★ " + (o.driver_rating.average10 / 10).toFixed(1) + " · " + count(o.driver_rating.count, "rating")}</Chip>
                  : <Chip>New driver</Chip>) : null}
                {o.saved_driver ? <Chip ok>Saved driver</Chip> : null}
              </Row>
              <FlashChips pricing={o.pricing} />
              <View testID="offer-keeps"><Chip ok>{keepsLine(o.pricing)}</Chip></View>
              <Muted small>{feeLine(o.pricing)}</Muted>
              {o.pricing.collection ? <Row><Chip icon={o.pricing.collection === "DIRECT" ? "cash" : "card"}>{payLine(o.pricing, o.direct_methods)}</Chip></Row> : null}
              <Button label={(conn.mode === "pilot" ? "Accept and pay " : "Accept for ") + money(o.pricing.total_cents)}
                onPress={act(() => accept(o), "Ride confirmed with " + niceName(o.driver_label) + ".")} />
            </Card>
          ))}
        </>
      )}
      <RescheduleBox r={r} />
      <Button kind="danger" label="Cancel request" onPress={act(() => api.post("/requests/{id}/cancel",
        { expected_version: r.version }, { id: r.id, action: "cancel:" + r.id }), "Request cancelled.")} />
    </Card>
  );
}

function PinBlock({ r, pins, setPin }: { r: Ride; pins: Record<string, string>; setPin: (id: string, pin: string) => void }) {
  const { api } = useApp();
  const act = useAct();
  if (r.pickup_change_pending) return <Banner>New pickup time {when(r.pickup_at)}. Waiting for your driver to confirm it.</Banner>;
  if (r.flight_advisory?.review_required) return <Banner kind="warn">Confirm your pickup time in the flight box above before getting your PIN.</Banner>;
  const shown = pins[r.id];
  if (shown && r.pin_status === "ACTIVE") {
    return (
      <View style={{ backgroundColor: "rgba(245,166,35,0.08)", borderWidth: 1, borderColor: "rgba(245,166,35,0.4)", borderRadius: 18, padding: 16, gap: 6 }}>
        <Row style={{ justifyContent: "space-between" }}>
          <Row style={{ gap: 6 }}>
            <Icon name="shield" size={16} color="#fcd34d" />
            <Text style={{ fontWeight: "700", color: "#fcd34d" }}>Your pickup PIN</Text>
          </Row>
          {/* Shown once per window by design: no refresh. Copy where the platform allows it (web). */}
          {globalThis.navigator?.clipboard ? (
            <Pressable accessibilityRole="button" accessibilityLabel="Copy PIN" onPress={() => { void globalThis.navigator.clipboard.writeText(shown); }}
              style={{ flexDirection: "row", alignItems: "center", gap: 6, minHeight: 36, paddingHorizontal: 12, borderRadius: 10, borderWidth: 1, borderColor: "rgba(245,166,35,0.4)" }}>
              <Icon name="copy" size={16} color="#fcd34d" />
              <Text style={{ color: "#fcd34d", fontWeight: "700", fontSize: 13 }}>Copy</Text>
            </Pressable>
          ) : null}
        </Row>
        <Text testID="pin" accessibilityLabel={"PIN " + shown.split("").join(" ")} style={{ fontSize: 38, fontWeight: "800", letterSpacing: 8, color: "#fcd34d", fontVariant: ["tabular-nums"] }}>{shown}</Text>
        <Text style={{ color: C.warn }}>Tell your driver. Valid until {r.pin_expires_at ? clock(r.pin_expires_at) : "soon"}.</Text>
      </View>
    );
  }
  if (r.driver_stage !== "ARRIVED") return <Banner kind="warn">When your driver arrives, check the car and plate, then get your pickup PIN here.</Banner>;
  if (r.pin_status === "ACTIVE") return <Banner kind="warn">A PIN was already shown on another screen. If you lost it, wait until {r.pin_expires_at ? clock(r.pin_expires_at) : "it expires"} and get a new one.</Banner>;
  return (
    <View style={{ gap: 8 }}>
      <Banner kind="warn">Your driver has arrived. Check that the car and plate match before you continue.</Banner>
      <Button label="The car matches. Show my PIN" onPress={act(async () => {
        const res = await api.post<{ pin?: string }>("/requests/{id}/issue-pin", { expected_version: r.version, identity_matched: true },
          { id: r.id, action: "pin:" + r.id });
        if (res.pin) setPin(r.id, res.pin);
      })} />
    </View>
  );
}

function LiveCard({ r, pins, setPin, plan }: { r: Ride; pins: Record<string, string>; setPin: (id: string, pin: string) => void; plan?: FlightPlan }) {
  const pricing = r.locked_pricing;
  useLiveAlerts(r);
  return (
    <Card highlight>
      <LiveHero r={r} />
      <TripTracker r={r} driver={false} />
      <Muted>{routeText(r)} · pickup {when(r.pickup_at)}{pricing?.total_cents ? " · " + money(pricing.total_cents) : ""}</Muted>
      <LiveSteps r={r} />
      <DriverRow r={r} />
      <SosBanner r={r} />
      <TollsBox r={r} driver={false} />
      <PickupNoteBox r={r} />
      <BookedBy r={r} />
      <DropoffChangeBox r={r} />
      <TripProfileBox r={r} />
      {r.sharing?.status === "ASSIGNED" ? <SharingBlock r={r} /> : null}
      <Needs r={r} />
      <FlightBox r={r} plan={plan} />
      {(r as Ride & { safety_review_required?: boolean }).safety_review_required ? null : <ContactBox r={r} />}
      <ArrivedBox r={r} />
      {r.status === "ASSIGNED" ? <PinBlock r={r} pins={pins} setPin={setPin} /> : <Banner kind="ok">Trip in progress. Enjoy the ride.</Banner>}
      <RiderPay r={r} />
      <RiderTip r={r} />
      <RiderFlight r={r} />
      <RescheduleBox r={r} />
      <ShareTripBox r={r} />
      <HelpButton r={r} />
    </Card>
  );
}

export function TripsScreen() {
  const { api, conn } = useApp();
  const { data, error } = useLoad(() => api.get<Ride[]>("/requests"));
  const pilot = conn.mode === "pilot";
  const { data: plans } = useLoad(() => (pilot ? api.get<FlightPlan[]>("/flight-plans") : Promise.resolve([] as FlightPlan[])), [pilot]);
  const { data: rated } = useLoad(() => api.get<{ ride_id: string }[]>("/feedback"), [pilot]);
  const [seen, setSeen] = useState<string[]>([]);
  const planFor = (r: Ride) => (plans ?? []).find((p) => p.ride_id === r.id);
  const isRated = (r: Ride) => (rated ?? []).some((f) => f.ride_id === r.id);
  const [pins, setPins] = useState<Record<string, string>>({});
  const setPin = (id: string, pin: string) => setPins((p) => ({ ...p, [id]: pin }));
  const rides = data ?? [];
  const byTime = (a: Ride, b: Ride) => a.pickup_at.localeCompare(b.pickup_at);
  // Active: on the way, or pickup in the next 12 hours. Upcoming: later. Past: done.
  // A ride finished in the last 3 hours stays under Active, to rate, tip or get the receipt.
  const justFinished = (r: Ride) => {
    const done = (r as Ride & { completed_at?: string }).completed_at;
    return r.status === "COMPLETED" && !!done && Date.now() - Date.parse(done) < JUST_FINISHED_MS;
  };
  const segOf = (r: Ride): Seg => justFinished(r) ? "ACTIVE" : (!LIVE.includes(r.status) && !OPEN.includes(r.status)) ? "PAST"
    : LIVE.includes(r.status) || Date.parse(r.pickup_at) - Date.now() < SOON_MS ? "ACTIVE" : "UPCOMING";
  const groups: Record<Seg, Ride[]> = { ACTIVE: [], UPCOMING: [], PAST: [] };
  for (const r of rides) groups[segOf(r)].push(r);
  const [chosen, setChosen] = useState<Seg | null>(null);
  const first = SEGS.find(([k]) => groups[k].length)?.[0] ?? "ACTIVE";
  const shown: Seg = chosen && groups[chosen].length ? chosen : first;
  const pick = (k: Seg) => (shown === k ? groups[k] : []);
  const live = pick("ACTIVE").concat(pick("UPCOMING")).filter((r) => LIVE.includes(r.status)).sort(byTime);
  const open = pick("ACTIVE").concat(pick("UPCOMING")).filter((r) => OPEN.includes(r.status)).sort(byTime);
  const past = (shown === "ACTIVE" ? pick("ACTIVE").filter(justFinished) : pick("PAST")).sort((a, b) => byTime(b, a));
  return (
    <View style={{ gap: 16 }}>
      <H1>Trips</H1>
      {pilot ? null : <ProposalCards />}
      <GuestCards />
      {error ? <Banner kind="warn">{error}</Banner> : null}
      {data && !rides.length ? <Empty>No trips yet. Book a ride to get offers from nearby drivers.</Empty> : null}
      {rides.length ? <Segmented label="Trips" value={shown} onChange={setChosen}
        options={SEGS.map(([k, name]) => [k, name + (groups[k].length ? " · " + groups[k].length : "")] as [Seg, string])} /> : null}
      {live.map((r) => <LiveCard key={r.id} r={r} pins={pins} setPin={setPin} plan={planFor(r)} />)}
      {open.map((r) => <OffersCard key={r.id} r={r} plan={planFor(r)} />)}
      {past.filter((r) => justFinished(r) && r.status === "COMPLETED" && !seen.includes(r.id)).map((r) => (
        <DoneCard key={"done-" + r.id} r={r} rated={isRated(r)} onDone={() => setSeen([...seen, r.id])} />
      ))}
      {shown === "ACTIVE" && past.some((r) => !justFinished(r) || seen.includes(r.id) || r.status !== "COMPLETED") ? <H2>Just finished</H2> : null}
      {past.filter((r) => !(justFinished(r) && r.status === "COMPLETED" && !seen.includes(r.id))).map((r) => (
        <Card key={r.id}>
          <Row style={{ justifyContent: "space-between" }}>
            <View style={{ flexShrink: 1 }}>
              <Text style={{ fontWeight: "700", color: C.ink }}>{routeText(r)}</Text>
              <Muted small>{when(r.pickup_at)}</Muted>
            </View>
            <Chip warn={r.status !== "COMPLETED"}>{r.status === "COMPLETED" ? "Completed" : "Cancelled"}</Chip>
          </Row>
          {r.status === "COMPLETED" && r.locked_pricing && !r.locked_pricing.collection
            ? <Muted small>Paid {money(r.locked_pricing.total_cents)} (test mode)</Muted> : null}
          {r.status === "COMPLETED" ? <RiderPay r={r} /> : null}
          {r.status === "COMPLETED" ? <RiderTip r={r} /> : null}
          {r.status === "COMPLETED" ? (
            <Row>
              {isRated(r) ? <Chip>Rated</Chip> : <RateButton r={r} />}
              <HelpButton r={r} compact />
            </Row>
          ) : null}
          {r.status === "COMPLETED" ? (
            <ReceiptButton r={r} />
          ) : null}
          <BlockDriverButton r={r} />
          {pilot && r.status === "COMPLETED" ? <RideAgainBox r={r} onBooked={() => setChosen("UPCOMING")} /> : null}
          <CarReport r={r} />
        </Card>
      ))}
      {pilot ? null : <MyDriversCard />}
    </View>
  );
}
