// SPDX-License-Identifier: AGPL-3.0-only
// Flash discounts (MATCH-05): a driver who just dropped off at an airport lists the empty
// trip home at 10/20/30% off. Riders booking from that airport see it; a matching booking
// gets that driver's discounted offer automatically. Mirrors web/app.html.
import React, { useState } from "react";
import { View } from "react-native";
import type { components } from "../api/schema";
import { useAct, useApp, useLoad } from "../app-context";
import { clock, count, money } from "../format";
import { Banner, Button, C, Card, Choices, H2, Label, Muted, Row, Segmented, Text } from "../ui";

type Anchor = components["schemas"]["ReturnAnchor"];
export type FlashListing = components["schemas"]["FlashListing"];
type MyListing = components["schemas"]["MyFlashListing"];

/** Rider, on Book: empty cars leaving an airport soon, at a discount. */
export function FlashBanner({ onUse, chosen }: { onUse: (l: FlashListing) => void; chosen: (l: FlashListing) => boolean }) {
  const { api } = useApp();
  const { data } = useLoad(() => api.get<FlashListing[]>("/empty-legs"));
  const list = (data ?? []).filter((l) => new Date(l.until).getTime() > Date.now()).slice(0, 3);
  if (!list.length) return null;
  return (
    <View style={{ gap: 8 }}>
      {list.map((l) => (
        <Card key={l.listing_id}>
          <View testID="flash-listing" style={{ gap: 6 }}>
            <Text style={{ fontWeight: "700", color: C.ink }}>{`Empty car leaving ${l.airport} for ${l.zone} · save ${l.discount_percent}%`}</Text>
            <Muted small>{`About ${money(l.flash_total_cents)} instead of ${money(l.regular_total_cents)}. Pickup from ${clock(l.earliest_pickup_at)}, until ${clock(l.until)}.`}</Muted>
            {chosen(l) ? <Muted small>{`Book with a pickup before ${clock(l.until)} and this driver's offer comes to you.`}</Muted>
              : <Button kind="ghost" testID="flash-use" label="Use this" onPress={() => onUse(l)} />}
          </View>
        </Card>
      ))}
    </View>
  );
}

/** Rider, on an offer: the flash label. */
export function FlashChips({ pricing }: { pricing: components["schemas"]["Pricing"] }) {
  if (!pricing.flash_discount_percent) return null;
  return (
    <View testID="flash-offer" style={{ gap: 4 }}>
      <Row>
        <View style={{ backgroundColor: C.okBg, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4 }}>
          <Text style={{ color: C.ok, fontWeight: "700", fontSize: 13 }}>{`Flash discount · save ${pricing.flash_discount_percent}%`}</Text>
        </View>
        {pricing.regular_total_cents ? <Muted small>{`Usually ${money(pricing.regular_total_cents)}`}</Muted> : null}
      </Row>
      <Muted small>This driver is heading back your way empty and offered a lower price.</Muted>
    </View>
  );
}

/** Driver, on Rides: list the empty trip home, or see the open listing. */
export function FlashDriver({ anchors }: { anchors: Anchor[] }) {
  const { api } = useApp();
  const act = useAct();
  const { data } = useLoad(() => api.get<MyListing[]>("/empty-legs/mine"));
  const latest = (data ?? []).find((l) => l.status === "OPEN" || Date.now() - Date.parse(l.until) < 3600000);
  const open = latest?.status === "OPEN";
  return (
    <>
      {latest ? (
        <Card>
          <View testID={"my-flash-" + latest.status} style={{ gap: 6 }}>
            <H2>{`Flash discount · ${latest.airport} → ${latest.zone}`}</H2>
            {open ? (
              <>
                <Text>{latest.paused ? "Paused: you can't take another ride right now." : `Pickups from ${clock(latest.earliest_pickup_at ?? latest.until)}.`}</Text>
                <Muted small>{`Until ${clock(latest.until)}.`}</Muted>
                <Muted small>{latest.offers_sent ? `${count(latest.offers_sent, "offer")} sent to riders.` : "No matching riders yet."}</Muted>
                <Button kind="danger" label="End listing" onPress={act(() => api.post("/empty-legs/{id}/end", {},
                  { id: latest.listing_id, action: "flash-end:" + latest.listing_id }), "Listing ended. Open offers were withdrawn.")} />
              </>
            ) : (
              <Muted small>{latest.status === "TAKEN" ? "A rider took it. The ride is in your schedule." : latest.status === "ENDED" ? "You ended this listing." : "This listing ran out."}</Muted>
            )}
            {latest.driver_fare_cents ? <Text style={{ color: C.ok, fontWeight: "700" }}>{`You earn ${money(latest.driver_fare_cents)}.`}</Text> : null}
          </View>
        </Card>
      ) : null}
      {open ? null : anchors.filter((a) => a.status === "COMPLETED").map((a) => <FlashForm key={a.id} anchor={a} />)}
    </>
  );
}

function FlashForm({ anchor }: { anchor: Anchor }) {
  const { api } = useApp();
  const act = useAct();
  const [zone, setZone] = useState(anchor.destination_choices.includes("Katy") ? "Katy" : anchor.destination_choices[0]);
  const [percent, setPercent] = useState("20");
  const [wait, setWait] = useState("45");
  const [here, setHere] = useState(false);
  const [open, setOpen] = useState(false);
  if (!open) return <Button kind="ghost" testID="flash-open" label="Driving home empty? Offer a flash discount" onPress={() => setOpen(true)} />;
  return (
    <Card>
      <H2>Driving home empty? Offer a flash discount</H2>
      <Muted small>{`Riders booking from ${anchor.airport} to your area see it. Anyone who books gets your offer at the lower price. You can end it any time.`}</Muted>
      <Label>Heading to</Label>
      <Choices label="Heading to" value={zone} onChange={setZone} options={anchor.destination_choices.map((z) => [z, z] as [string, string])} />
      <Segmented label="Discount" value={percent} onChange={setPercent} options={[["10", "10% off"], ["20", "20% off"], ["30", "30% off"]]} />
      <Segmented label="Wait up to" value={wait} onChange={setWait} options={[["30", "30 min"], ["45", "45 min"], ["60", "60 min"]]} />
      <Segmented label="At the airport" value={here ? "yes" : "no"} onChange={(v) => setHere(v === "yes")}
        options={[["no", "Not confirmed"], ["yes", `I'm still at ${anchor.airport}`]]} />
      {here ? null : <Banner>{`Confirm you're still at ${anchor.airport} first.`}</Banner>}
      <Button testID="flash-post" label="Offer a flash discount" disabled={!here} onPress={act(() => api.post("/empty-legs",
        { anchor_id: anchor.id, zone, discount_percent: Number(percent), wait_min: Number(wait), at_airport: true },
        { action: `flash:${anchor.id}:${zone}:${percent}:${wait}` }),
        `Listed. Riders going to ${zone} get your offer at ${percent}% off.`)} />
    </Card>
  );
}
