// SPDX-License-Identifier: AGPL-3.0-only
// Shared rides (quick demo): nonstop, up to 1 stop or up to 2 stops; both riders say yes;
// drivers take the whole shared trip at a fixed price. Mirrors web/app.html.
import React from "react";
import { View } from "react-native";
import type { Ride } from "../api/client";
import type { components } from "../api/schema";
import { useAct, useApp } from "../app-context";
import { clock, count, ends, money, when } from "../format";
import { Banner, Button, C, Card, H2, Muted, Row, Segmented, Text } from "../ui";

type SharedTrip = components["schemas"]["SharedTrip"];
export type ShareStops = 0 | 1 | 2;
export type Fallback = "RIDE_ALONE" | "CANCEL";
const ORDINAL = ["", "1st", "2nd", "3rd"];

export function ShareChoice({ stops, setStops, fallback, setFallback, privateOnly }: {
  stops: ShareStops; setStops: (v: ShareStops) => void; fallback: Fallback; setFallback: (v: Fallback) => void; privateOnly: boolean;
}) {
  if (privateOnly) return <Muted small>Wheelchair rides and rides with child seats or stops stay private.</Muted>;
  return (
    <View style={{ gap: 8 }}>
      <Segmented label="Share your ride" value={String(stops)} onChange={(v) => setStops(Number(v) as ShareStops)}
        options={[["0", "Nonstop"], ["1", "Up to 1 stop · save 20%"], ["2", "Up to 2 stops · save up to 30%"]]} />
      {stops ? (
        <>
          <Segmented label="If no one matches" value={fallback} onChange={setFallback}
            options={[["RIDE_ALONE", "Ride alone at the regular fare"], ["CANCEL", "Cancel my request"]]} />
          <Muted small>We match riders starting near you and going to the same place within 15 minutes. You'll see the shared price and say yes before anything is booked. Each stop adds up to about 10 minutes.</Muted>
        </>
      ) : null}
    </View>
  );
}

/** What a rider sees about sharing on a waiting or booked ride. */
export function SharingBlock({ r }: { r: Ride }) {
  const { api, conn } = useApp();
  const act = useAct();
  const s = r.sharing;
  const setShare = (stops: number) => api.post("/requests/{id}/share-ride", { max_stops: stops, if_no_match: s?.if_no_match ?? "RIDE_ALONE" },
    { id: r.id, action: `share-ride:${r.id}:${stops}:${r.version}` });
  const answer = (yes: boolean) => api.post("/requests/{id}/share-answer", { group_id: s!.group_id!, accept: yes },
    { id: r.id, action: `share-answer:${s!.group_id}:${yes ? "yes" : "no"}` });
  if (!s) {
    const extra = r as Ride & { wheelchair_accessible?: boolean; child_seats?: number; stops?: unknown[] };
    if (conn.mode === "pilot" || r.status !== "REQUESTED" || extra.wheelchair_accessible || extra.child_seats || extra.stops?.length) return null;
    return (
      <Row style={{ flexWrap: "wrap" }}>
        <Button kind="ghost" label="Up to 1 stop · save 20%" onPress={act(() => setShare(1), "Looking for a rider to share with.")} />
        <Button kind="ghost" label="Up to 2 stops · save up to 30%" onPress={act(() => setShare(2), "Looking for a rider to share with.")} />
      </Row>
    );
  }
  const to = ends(r)[1];
  if (s.status === "LOOKING") {
    return (
      <View testID="sharing-looking" style={{ gap: 6 }}>
        <Banner>{`Looking for a rider to share with (up to ${count(s.max_stops, "stop")}). Private offers still come in; accept one any time.`}</Banner>
        <Button kind="ghost" label="Stop sharing" onPress={act(() => setShare(0), "Sharing off. Your ride is nonstop.")} />
      </View>
    );
  }
  if (s.status === "PROPOSED" && !s.you_said_yes) {
    return (
      <View testID="sharing-offer" style={{ gap: 6, backgroundColor: C.warnBg, borderWidth: 1, borderColor: "#5b4a1d", borderRadius: 12, padding: 12 }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>{(s.riders === 2 ? "Another rider near you is" : `${(s.riders ?? 2) - 1} riders near you are`) + ` going to ${to} around the same time.`}</Text>
        <Text style={{ color: C.ink }}>{`Share and pay ${money(s.your_fare_cents ?? 0)} instead of ${money(s.solo_fare_cents ?? 0)} (save ${s.discount_percent}%, adds up to ${s.extra_minutes_max} min).`}</Text>
        <Muted small>{`Answer by ${clock(s.answer_by ?? r.pickup_at)}. No names or addresses are shared.`}</Muted>
        <Row>
          <Button label="Share" onPress={act(() => answer(true), "Thanks. We'll tell you when everyone has said yes.")} />
          <Button kind="ghost" label="No thanks" onPress={act(() => answer(false), "Your ride stays nonstop.")} />
        </Row>
      </View>
    );
  }
  const text = s.status === "PROPOSED" ? `You said yes. Waiting for the other ${s.riders === 2 ? "rider" : "riders"} to answer.`
    : s.status === "MATCHED" ? `Matched! You're sharing with ${count((s.riders ?? 2) - 1, "other rider")} for ${money(s.your_fare_cents ?? 0)}. A driver will take the shared trip soon. You pick up ${ORDINAL[s.pickup_order ?? 1]}.`
    : s.status === "ASSIGNED" ? `Shared ride · you're picked up ${ORDINAL[s.pickup_order ?? 1]} of ${s.riders} · you pay ${money(s.your_fare_cents ?? 0)} (save ${s.discount_percent}%)`
    : s.status === "NO_MATCH" ? "No one to share with this time. Your request continues as a private ride at the regular fare."
    : "You didn't answer in time, so we stopped looking.";
  return (
    <View testID={"sharing-" + s.status.toLowerCase()} style={{ gap: 6 }}>
      <Banner kind={s.status === "MATCHED" || s.status === "ASSIGNED" ? "ok" : "info"}>{text}</Banner>
      {s.status === "NO_ANSWER" ? <Button kind="ghost" label="Look again" onPress={act(() => setShare(s.max_stops), "Looking for a rider to share with.")} /> : null}
    </View>
  );
}

export function SharedTripCard({ t }: { t: SharedTrip }) {
  const { api, setTab } = useApp();
  const act = useAct();
  return (
    <Card highlight>
      <Row style={{ justifyContent: "space-between" }}>
        <H2>{`Shared trip · ${t.from_area} → ${t.to_area}`}</H2>
        <Text style={{ color: C.ink, fontWeight: "700" }}>{count(t.riders, "rider")}</Text>
      </Row>
      <Muted small>{`Pickup ${when(t.pickup_window_start)} – ${clock(t.pickup_window_end)}`}</Muted>
      <Text style={{ color: C.ink }}>{`${count(t.riders, "rider")} in ${t.from_area} going to ${t.to_area}. Pickups in the same area, up to ${t.extra_minutes} extra minutes.`}</Text>
      <Text testID="shared-earn" style={{ color: C.ink, fontWeight: "700" }}>{`You earn ${money(t.driver_total_cents)} (vs ${money(t.solo_fare_cents)} for one rider)`}</Text>
      <Button label="Take shared trip" onPress={act(async () => {
        await api.post("/shared-trips/{id}/take", {}, { id: t.shared_trip_id, action: "take-shared:" + t.shared_trip_id });
        setTab("rides");
      }, "Shared trip added to your rides.")} />
    </Card>
  );
}
