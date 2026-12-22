// SPDX-License-Identifier: AGPL-3.0-only
// Driver businesses (quick demo): an owner's calendar and customers; riders' "My drivers"
// and rides their driver entered for them. Synthetic data only.
import React, { useState } from "react";
import { View } from "react-native";
import type { components } from "../api/schema";
import { useAct, useApp, useLoad } from "../app-context";
import { AIRPORT_NAMES, DATA, clock, count, money, niceName, placesIn, when } from "../format";
import { Banner, Button, C, Card, Chip, Choices, Empty, Field, H1, H2, Muted, Row, Segmented, Text } from "../ui";

type Business = components["schemas"]["Business"];
type Customer = components["schemas"]["Customer"];
type MyDriver = components["schemas"]["MyDriver"];
type Proposal = components["schemas"]["RideProposal"];
type Calendar = components["schemas"]["Calendar"];
type Item = components["schemas"]["CalendarItem"];

const KIND: Record<string, string> = { RIDE: "Booked", DONE: "Done", REQUEST: "Request", PROPOSAL: "Waiting for rider", BLOCK: "Blocked" };
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const dayName = (ymd: string) => new Date(ymd + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
const localDay = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: "America/Chicago" });

// ---------- Rider ----------
export function useMyDrivers() {
  const { api, conn } = useApp();
  const { data } = useLoad(() => (conn.mode === "pilot" ? Promise.resolve([] as MyDriver[]) : api.get<MyDriver[]>("/my-drivers")), [conn.mode]);
  return data ?? [];
}

export type DriverPick = { driver: string; policy: "FIRST" | "ONLY" };

/** Rider, when booking: any driver, or one of my drivers. */
export function DriverChoice({ value, onChange }: { value: DriverPick; onChange: (v: DriverPick) => void }) {
  const mine = useMyDrivers();
  if (!mine.length) return null;
  const chosen = mine.find((d) => d.driver_id === value.driver);
  return (
    <View style={{ gap: 6 }}>
      <Choices label="Driver" value={value.driver || "ANY"} onChange={(d) => onChange({ ...value, driver: d === "ANY" ? "" : d })}
        options={[["ANY", "Any driver"], ...mine.map((d) => [d.driver_id, d.business_name] as [string, string])]} />
      {chosen ? (
        <>
          <Segmented label="If they can't take it" value={value.policy} onChange={(p) => onChange({ ...value, policy: p })}
            options={[["FIRST", "Then any driver"], ["ONLY", "Only this driver"]]} />
          <Muted small>{`Books up to ${count(chosen.booking_days, "day")} ahead.`}</Muted>
        </>
      ) : null}
    </View>
  );
}

export function driverFields(pick: DriverPick) {
  return pick.driver ? { driver_id: pick.driver, driver_policy: pick.policy } : {};
}

export function MyDriversCard() {
  const { api, conn, refresh } = useApp();
  const act = useAct();
  const [code, setCode] = useState("");
  const { data } = useLoad(() => api.get<MyDriver[]>("/my-drivers"));
  if (conn.mode === "pilot") return null;
  return (
    <Card>
      <H2>My drivers</H2>
      <Muted small>Book a driver you know directly. Ask them for their code.</Muted>
      {(data ?? []).map((d) => (
        <Row key={d.driver_id} style={{ justifyContent: "space-between" }}>
          <View><Text style={{ fontWeight: "700", color: C.ink }}>{d.business_name}</Text><Muted small>{`${count(d.rides, "ride")} together`}</Muted></View>
          <Button kind="ghost" label="Leave" testID={"leave-" + d.driver_id}
            onPress={act(() => api.post("/my-drivers/{id}/leave", {}, { id: d.driver_id, action: "leave:" + d.driver_id + ":" + Date.now() }).then(refresh))} />
        </Row>
      ))}
      <Field label="Driver's code" value={code} onChangeText={setCode} autoCapitalize="characters" placeholder="RG-XXXXXX" testID="driver-code" />
      <Button label="Add" testID="add-driver" onPress={act(async () => {
        await api.post("/my-drivers", { code }, { action: "join:" + code.trim().toUpperCase() });
        setCode("");
        refresh();
      }, "Driver added. Pick them when you book.")} />
    </Card>
  );
}

export function ProposalCards() {
  const { api, conn } = useApp();
  const act = useAct();
  const { data } = useLoad(() => (conn.mode === "pilot" ? Promise.resolve([] as Proposal[]) : api.get<Proposal[]>("/ride-proposals")), [conn.mode]);
  return (
    <>
      {(data ?? []).filter((p) => p.status === "PROPOSED").map((p) => (
        <Card key={p.id} highlight>
          <Text style={{ fontWeight: "700", color: C.ink }}>{`${p.business_name} booked a ride for you`}</Text>
          <Text style={{ color: C.ink }}>{`${p.origin_label} → ${p.destination_label}`}</Text>
          <Muted small>{`${when(p.pickup_at)} · driver's fare ${money(p.fare_cents)}`}</Muted>
          <Row>
            <View style={{ flex: 1 }}><Button label="Confirm" testID={"confirm-" + p.id}
              onPress={act(async () => {
                const done = await api.post<Proposal>("/ride-proposals/{id}/confirm", {}, { id: p.id, action: "confirm:" + p.id });
                if (done.status !== "CONFIRMED") throw new Error(`Your driver can't take this ride: ${done.unavailable_reason ?? ""}. Nothing was booked.`);
              }, "Confirmed. Your driver is booked.")} /></View>
            <View style={{ flex: 1 }}><Button kind="ghost" label="Decline" testID={"decline-" + p.id}
              onPress={act(() => api.post("/ride-proposals/{id}/decline", {}, { id: p.id, action: "decline:" + p.id }), "Declined.")} /></View>
          </Row>
        </Card>
      ))}
    </>
  );
}

// ---------- Driver ----------
function BusinessForm({ b }: { b: Business }) {
  const { api, refresh } = useApp();
  const act = useAct();
  const [name, setName] = useState(b.name ?? "");
  const [days, setDays] = useState(String(b.booking_days));
  const [max, setMax] = useState(String(b.max_rides_per_day));
  const [start, setStart] = useState(b.start);
  const [end, setEnd] = useState(b.end);
  const [workdays, setWorkdays] = useState<number[]>(b.workdays);
  const [market, setMarket] = useState<"FILL_GAPS" | "OWN_ONLY">(b.marketplace as "FILL_GAPS" | "OWN_ONLY");
  return (
    <View style={{ gap: 10 }}>
      <Field label="Business name" value={name} onChangeText={setName} placeholder="e.g. Katy Airport Cars" testID="biz-name" />
      <Row>
        <View style={{ flex: 1 }}><Field label="Book up to (days ahead)" value={days} onChangeText={setDays} keyboardType="number-pad" /></View>
        <View style={{ flex: 1 }}><Field label="Most rides in a day" value={max} onChangeText={setMax} keyboardType="number-pad" /></View>
      </Row>
      <Row>
        <View style={{ flex: 1 }}><Field label="Start" value={start} onChangeText={setStart} placeholder="04:00" testID="biz-start" /></View>
        <View style={{ flex: 1 }}><Field label="End" value={end} onChangeText={setEnd} placeholder="21:00" testID="biz-end" /></View>
      </Row>
      <Row style={{ flexWrap: "wrap" }}>
        {DAYS.map((d, i) => (
          <Button key={d} kind={workdays.includes(i) ? "primary" : "ghost"} label={d} testID={"day-" + d}
            onPress={() => setWorkdays(workdays.includes(i) ? workdays.filter((x) => x !== i) : [...workdays, i].sort())} />
        ))}
      </Row>
      <Segmented label="Co-op rides" value={market} onChange={setMarket} options={[["FILL_GAPS", "Fill my gaps"], ["OWN_ONLY", "Own rides only"]]} />
      <Button label={b.enabled ? "Save" : "Turn on My business"} testID="save-business" onPress={act(async () => {
        await api.post("/business", { name, booking_days: Number(days), notice_minutes: b.notice_minutes, buffer_minutes: b.buffer_minutes,
          max_rides_per_day: Number(max), marketplace: market, workdays, start, end, expected_version: b.version },
          { action: `business:${b.version}:${name}:${days}:${max}:${start}:${end}:${workdays.join("")}:${market}` });
        refresh();
      }, b.enabled ? "Saved." : "My business is on. Share your code with your customers.")} />
    </View>
  );
}

function ItemCard({ x }: { x: Item }) {
  const { api, setTab } = useApp();
  const act = useAct();
  return (
    <Card>
      {x.drive_minutes_before != null ? <Muted small>{`${x.drive_minutes_before} min drive`}</Muted> : null}
      {x.conflict ? <Banner kind="warn">Not enough time to get here from the ride before.</Banner> : null}
      <Row style={{ justifyContent: "space-between" }}>
        <Text style={{ fontWeight: "700", color: C.ink }}>{`${clock(x.start)}–${clock(x.end)}`}</Text>
        <Chip warn={x.kind === "REQUEST"}>{KIND[x.kind]}</Chip>
      </Row>
      <Text style={{ color: C.ink }}>{x.label + (x.rider_id ? " · " + niceName(x.rider_id) : "")}</Text>
      {x.fare_cents ? <Muted small>{"Fare " + money(x.fare_cents)}</Muted> : null}
      {x.flight ? <Muted small>{"Flight " + x.flight}</Muted> : null}
      {x.kind === "REQUEST" ? <Button kind="ghost" label="Answer in Today" onPress={() => setTab("today")} /> : null}
      {x.kind === "BLOCK" ? <Button kind="ghost" label="Remove block"
        onPress={act(() => api.post("/business/blocks/{id}/remove", {}, { id: x.id, action: "unblock:" + x.id }), "Block removed.")} /> : null}
      {x.kind === "PROPOSAL" ? <Button kind="ghost" label="Withdraw"
        onPress={act(() => api.post("/business/rides/{id}/withdraw", {}, { id: x.id, action: "withdraw-ride:" + x.id }), "Withdrawn.")} /> : null}
    </Card>
  );
}

function AddRide({ customers }: { customers: Customer[] }) {
  const { api } = useApp();
  const act = useAct();
  const [picked, setRider] = useState("");
  // The list can arrive after the form first shows: fall back to the first customer, never "" (#116).
  const rider = customers.some((c) => c.rider_id === picked) ? picked : customers[0]?.rider_id ?? "";
  const [from, setFrom] = useState("IAH");
  const [to, setTo] = useState("Katy");
  const tomorrow = new Date(Date.now() + 86400000);
  tomorrow.setHours(15, 0, 0, 0);
  const [at, setAt] = useState(tomorrow.toISOString().slice(0, 16));
  const areaNames = Array.from(new Set(DATA.places.map((p) => p.area)));
  if (!customers.length) return <Muted small>Add customers first: share your code.</Muted>;
  return (
    <View style={{ gap: 10 }}>
      <Choices label="Customer" value={rider} onChange={setRider} options={customers.map((c) => [c.rider_id, niceName(c.rider_id)] as [string, string])} />
      <Choices label="From" value={from} onChange={setFrom} options={areaNames.map((a) => [a, AIRPORT_NAMES[a] ?? a] as [string, string])} />
      <Choices label="To" value={to} onChange={setTo} options={areaNames.map((a) => [a, AIRPORT_NAMES[a] ?? a] as [string, string])} />
      <Field label="Pickup (YYYY-MM-DDTHH:MM)" value={at} onChangeText={setAt} testID="add-at" />
      <Muted small>Your customer gets the ride to confirm. It's booked when they say yes.</Muted>
      <Button label="Send to customer" testID="send-ride" onPress={act(() => api.post("/business/rides", {
        rider_id: rider, origin_id: placesIn(from)[0].id, destination_id: placesIn(to)[0].id, pickup_at: new Date(at).toISOString(),
        vehicle: "SEDAN", seats: 1, bags: 1, fare_cents: null }, { action: `add-ride:${rider}:${from}:${to}:${at}` }),
        "Sent. It appears on your calendar when your customer confirms.")} />
    </View>
  );
}

export function CalendarScreen() {
  const { api } = useApp();
  const { data: b } = useLoad(() => api.get<Business>("/business"));
  const { data: cal } = useLoad(() => api.get<Calendar>("/business/calendar"));
  const { data: customers } = useLoad(() => api.get<Customer[]>("/business/customers"));
  const [mode, setMode] = useState<"DAY" | "WEEK" | "LIST">("DAY");
  const [day, setDay] = useState<string | null>(null);
  if (!b) return <H1>Calendar</H1>;
  if (!b.enabled) {
    return (
      <View style={{ gap: 16 }}>
        <H1>Calendar</H1>
        <Card>
          <H2>Run your own business here</H2>
          <Muted>Your customers book you directly with your code, you add rides for people who call, and RideGuru keeps the calendar, the insurance and the receipts. No commission.</Muted>
          <BusinessForm b={b} />
        </Card>
      </View>
    );
  }
  const days = cal?.days ?? [];
  const current = days.find((d) => d.date === day) ?? days[0];
  return (
    <View style={{ gap: 16 }}>
      <H1>Calendar</H1>
      <Card>
        <Row style={{ justifyContent: "space-between" }}><H2>{b.name ?? ""}</H2><Chip>{b.invite_code}</Chip></Row>
        <Muted small>{`Customers add you with this code. ${count(b.customers, "customer")}. ` + (b.marketplace === "OWN_ONLY" ? "Own rides only." : "Co-op rides fill your gaps.")}</Muted>
      </Card>
      <Segmented label="Calendar view" value={mode} onChange={setMode} options={[["DAY", "Day"], ["WEEK", "Week"], ["LIST", "List"]]} />
      {mode === "DAY" && current ? (
        <>
          <Choices label="Day" value={current.date} onChange={setDay}
            options={days.map((d) => [d.date, dayName(d.date) + (d.rides ? " · " + d.rides : "")] as [string, string])} />
          <Muted small>{current.working && current.hours ? `Working ${current.hours[0]}–${current.hours[1]} · ${current.rides} of ${cal?.max_rides_per_day} rides` : "Day off"}</Muted>
          {current.items.length ? current.items.map((x) => <ItemCard key={x.id} x={x} />) : <Empty>Nothing booked this day.</Empty>}
        </>
      ) : null}
      {mode === "WEEK" ? days.map((d) => (
        <Card key={d.date}>
          <Row style={{ justifyContent: "space-between" }}>
            <Text style={{ fontWeight: "700", color: C.ink }}>{dayName(d.date)}</Text>
            <Muted small>{d.working ? count(d.rides, "ride") : "Off"}</Muted>
          </Row>
          {d.items.map((x) => <Muted key={x.id} small>{`${clock(x.start)} ${x.label} · ${KIND[x.kind]}`}</Muted>)}
        </Card>
      )) : null}
      {mode === "LIST" ? (days.flatMap((d) => d.items).length
        ? days.flatMap((d) => d.items).map((x) => (
          <View key={x.id} style={{ gap: 4 }}><Muted small>{dayName(localDay(x.start))}</Muted><ItemCard x={x} /></View>))
        : <Empty>Nothing in the next 7 days.</Empty>) : null}
      <Card><H2>Add a ride for a customer</H2><AddRide customers={customers ?? []} /></Card>
      <Card>
        <H2>Customers</H2>
        {(customers ?? []).length ? (customers ?? []).map((c) => (
          <Row key={c.rider_id} style={{ justifyContent: "space-between" }}>
            <Text style={{ color: C.ink, fontWeight: "600" }}>{niceName(c.rider_id)}</Text>
            <Muted small>{count(c.rides, "ride") + (c.note ? " · " + c.note : "")}</Muted>
          </Row>
        )) : <Muted small>{`No customers yet. Share your code ${b.invite_code}.`}</Muted>}
      </Card>
      <Card><H2>Business settings</H2><BusinessForm b={b} /></Card>
    </View>
  );
}
