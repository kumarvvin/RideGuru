// SPDX-License-Identifier: AGPL-3.0-only
// #133: arrange a ride for another adult with their own rider account. Nothing is requested or charged
// until they accept; it then becomes their ride. The booker sees only what the rider chooses to share.
import React, { useState } from "react";
import { Pressable, View } from "react-native";
import type { components } from "../api/schema";
import type { Ride } from "../api/client";
import { useApp, useLoad } from "../app-context";
import { VEHICLE_NAMES, money, when } from "../format";
import { Button, C, Card, Chip, Field, H2, Muted, Row, Segmented, Text } from "../ui";

type Guest = components["schemas"]["GuestBooking"];
const STATUS: Record<string, string> = { PENDING: "Waiting for an answer", ACCEPTED: "Accepted", DECLINED: "Declined", REVOKED: "Withdrawn", EXPIRED: "Expired" };
const RIDE: Record<string, string> = { REQUESTED: "Getting offers", ASSIGNED: "Driver confirmed", IN_PROGRESS: "On the way", CANCELLED: "Cancelled", EXPIRED: "No driver found", ENDED: "Trip over" };
const OVER = ["COMPLETED", "CANCELLED", "EXPIRED", "ENDED"];

/** On the booking sheet: who's riding, and the other rider's username. */
export function WhoRides({ forWhom, setForWhom, traveler, setTraveler }:
  { forWhom: "ME" | "OTHER"; setForWhom: (v: "ME" | "OTHER") => void; traveler: string; setTraveler: (v: string) => void }) {
  return (
    <View style={{ gap: 6 }}>
      <Segmented label="Who's riding?" value={forWhom} onChange={setForWhom} options={[["ME", "Me"], ["OTHER", "Someone else"]]} />
      {forWhom === "OTHER" ? <>
        <Field label="Their RideGuru username" value={traveler} onChangeText={setTraveler} maxLength={80} autoCapitalize="none" testID="where-traveler" />
        <Muted small>They see this price and accept or decline. Nothing is booked or charged until they accept. They pay, hold the PIN and choose what you see.</Muted>
      </> : null}
    </View>
  );
}

/** Send the proposal instead of booking. The command is the one the sheet would book for "Me". */
export async function proposeFor(api: ReturnType<typeof useApp>["api"], traveler: string, command: Record<string, unknown>) {
  const who = traveler.trim();
  if (!who) throw new Error("Enter their RideGuru username.");
  const keep = ["origin", "destination", "pickup_at", "return_at", "vehicle", "seats", "bags", "price_mode", "comfort", "pickup_note"];
  const itinerary = Object.fromEntries(Object.entries(command).filter(([k, v]) => keep.includes(k) && v !== undefined));
  const action = "guest:" + who + ":" + String(command.pickup_at).slice(0, 16) + ":" + command.vehicle;
  return api.post<Guest>("/guest-bookings", { traveler: who, itinerary } as never, { action });
}

export function BookedBy({ r }: { r: Ride }) {
  const name = (r as Ride & { booked_by_name?: string }).booked_by_name;
  return name ? <Muted small testID="booked-by">Arranged by {name}. It's your ride: you hold the PIN and choose what they see.</Muted> : null;
}

function Received({ g, reload }: { g: Guest; reload: () => void }) {
  const { api, toast, refresh, conn } = useApp();
  const [share, setShare] = useState(false);
  const answer = (accept: boolean) => async () => {
    try {
      await api.post("/guest-bookings/{id}/answer",
        (accept ? { expected_version: g.version, accept, share_updates: share, pay_with: conn.mode === "pilot" ? "IN_APP" : "EITHER" }
          : { expected_version: g.version, accept }) as never, { id: g.id, action: "guest-answer:" + g.id + ":" + g.version });
      toast(accept ? "Accepted. It's your ride now: drivers are sending offers." : "Declined. Nothing was booked.");
    } catch (e) { toast((e as Error).message, true); }
    reload(); refresh();
  };
  return (
    <Card highlight>
      <Text style={{ fontWeight: "700", color: C.ink }}>{g.booker_name} arranged a ride for you</Text>
      <Muted small>{when(g.pickup_at)} · {g.pickup_label ?? "Pickup"} → {g.dropoff_label ?? "Drop-off"} · {VEHICLE_NAMES[g.vehicle] ?? g.vehicle}</Muted>
      <Text>About {money(g.price_shown.suggested_total_cents)}, never more than {money(g.price_shown.max_total_cents)}. You pay, and you choose the driver's offer.</Text>
      {g.pickup_note ? <Muted small>Note for the driver: {g.pickup_note}</Muted> : null}
      <Pressable accessibilityRole="checkbox" accessibilityState={{ checked: share }} testID={"guest-share-" + g.id} onPress={() => setShare(!share)}
        style={{ flexDirection: "row", gap: 8, alignItems: "center", minHeight: 44 }}>
        <Text style={{ fontWeight: "700", color: share ? C.ok : C.muted }}>{share ? "☑" : "☐"}</Text>
        <Text style={{ flexShrink: 1 }}>Share trip updates with {g.booker_name} (status, driver's first name and car, final total; never your PIN or location)</Text>
      </Pressable>
      <Muted small>Answer by {when(g.expires_at)}.</Muted>
      <Row>
        <Button kind="accent" testID={"guest-accept-" + g.id} label="Accept and request offers" onPress={answer(true)} />
        <Button kind="ghost" label="Decline" onPress={answer(false)} />
      </Row>
    </Card>
  );
}

/** Trips: proposals waiting for your answer, sharing you can stop, and rides you arranged. */
export function GuestCards() {
  const { api, toast, refresh } = useApp();
  const { data, reload } = useLoad(() => api.get<{ sent: Guest[]; received: Guest[] }>("/guest-bookings"));
  if (!data) return null;
  const day = Date.now() - 86400000;
  const sent = data.sent.filter((g) => g.status === "PENDING" || Date.parse(g.decided_at ?? g.created_at) > day
    || (g.status === "ACCEPTED" && Date.parse(g.pickup_at) > day));
  const sharing = data.received.filter((g) => g.status === "ACCEPTED" && g.rides.some((rd) => !OVER.includes(rd.status)));
  const act = (fn: () => Promise<unknown>, done: string) => async () => {
    try { await fn(); toast(done); } catch (e) { toast((e as Error).message, true); }
    reload(); refresh();
  };
  return (
    <>
      {data.received.filter((g) => g.status === "PENDING").map((g) => <Received key={g.id} g={g} reload={reload} />)}
      {sharing.map((g) => (
        <Card key={"share-" + g.id}>
          <Muted small>Arranged by {g.booker_name}. {g.share_updates ? "They see trip updates." : "They don't see trip updates."}</Muted>
          <Button kind="ghost" label={g.share_updates ? "Stop sharing" : "Share updates"} onPress={act(
            () => api.post("/guest-bookings/{id}/sharing", { expected_version: g.version, share_updates: !g.share_updates } as never,
              { id: g.id, action: "guest-sharing:" + g.id + ":" + g.version }),
            g.share_updates ? "Stopped sharing." : "Sharing trip updates.")} />
        </Card>
      ))}
      {sent.length ? (
        <Card>
          <H2>Rides you arranged</H2>
          {sent.map((g) => (
            <View key={g.id} style={{ gap: 4 }} testID={"guest-sent-" + g.id}>
              <Row style={{ justifyContent: "space-between" }}>
                <Text style={{ flexShrink: 1 }}>For {g.traveler_name} · {when(g.pickup_at)}</Text>
                <Chip ok={g.status === "ACCEPTED"} warn={g.status === "PENDING"}>{STATUS[g.status] ?? g.status}</Chip>
              </Row>
              {g.rides.map((rd, i) => (
                <Muted small key={i}>{rd.status === "COMPLETED" ? "Completed · " + money(rd.total_cents ?? 0)
                  : (RIDE[rd.status] ?? "Booked") + (rd.driver_first_name ? " · " + rd.driver_first_name + (rd.car ? ", " + rd.car : "") : "")}</Muted>
              ))}
              {g.status === "ACCEPTED" && !g.share_updates ? <Muted small>They accepted. They chose not to share trip updates.</Muted> : null}
              {g.status === "PENDING" ? <Button kind="ghost" label="Withdraw" onPress={act(
                () => api.post("/guest-bookings/{id}/revoke", { expected_version: g.version } as never, { id: g.id, action: "guest-revoke:" + g.id + ":" + g.version }),
                "Withdrawn. Nothing was booked.")} /> : null}
            </View>
          ))}
        </Card>
      ) : null}
    </>
  );
}
