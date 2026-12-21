// SPDX-License-Identifier: AGPL-3.0-only
// Book an airport or city ride, one way or round trip, in one request (POST /itineraries).
import React, { useMemo, useState } from "react";
import { Pressable, View, Linking } from "react-native";
import { useApp } from "../app-context";
import {
  AIRPORT_NAMES, DATA, STOP_NAMES, VEHICLE_NAMES, WHEELCHAIR_VEHICLES, cityAreas, clock, count, estimate,
  maxBags, maxSeats, miles, placesIn, when,
} from "../format";
import { Banner, Button, C, Card, Choices, H1, H2, Label, Muted, Row, Segmented, Stepper, StickyBar, Text } from "../ui";
import { locale } from "../i18n";
import { ShareChoice, type Fallback, type ShareStops } from "./Sharing";
import { FlashBanner } from "./Flash";
import { WhereTo, setTestPlaces, wantsTestPlaces } from "./WhereTo";
import { PayChoice, type PayWith } from "./Pay";
import { ComfortChoice, comfortField, NO_COMFORT } from "./Comfort";
import { DriverChoice, driverFields, type DriverPick } from "./Business";
import { FlightBox, flightField, newFlight, type FlightPick } from "./Flight";

type Stop = { kind: "FOOD" | "GROCERY" | "RESTROOM"; minutes: number };

const DAY_MS = 86400000;

/** A pickup time picker that works the same on phones and the web: a day, an hour and a quarter. */
export function TimePicker({ label, value, onChange, days = 7 }: { label: string; value: Date; onChange: (d: Date) => void; days?: number }) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const options: [string, string][] = Array.from({ length: days }, (_, i) => {
    const d = new Date(today.getTime() + i * DAY_MS);
    const name = i === 0 ? "Today" : i === 1 ? "Tomorrow" : d.toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
    return [String(i), name];
  });
  const dayIndex = Math.max(0, Math.round((new Date(value).setHours(0, 0, 0, 0) - today.getTime()) / DAY_MS));
  const set = (day: number, hour: number, minute: number) => {
    const d = new Date(today.getTime() + day * DAY_MS);
    d.setHours(hour, minute, 0, 0);
    onChange(d);
  };
  const hour = value.getHours();
  const minute = value.getMinutes() - (value.getMinutes() % 15);
  return (
    <View style={{ gap: 8 }}>
      <Label>{label}</Label>
      <Choices label={label + " day"} value={String(dayIndex)} options={options} onChange={(d) => set(Number(d), hour, minute)} />
      <Row>
        <Stepper label={label + " hour"} value={hour} min={0} max={23} unit={["hour", "hours"]} onChange={(h) => set(dayIndex, h, minute)}
          format={(h) => (h % 12 || 12) + (h < 12 ? " AM" : " PM")} />
        <Segmented label={label + " minutes"} value={String(minute)} onChange={(m) => set(dayIndex, hour, Number(m))}
          options={[["0", ":00"], ["15", ":15"], ["30", ":30"], ["45", ":45"]]} />
      </Row>
      <Text style={{ color: C.ink, fontWeight: "700" }}>{when(value.toISOString())}</Text>
    </View>
  );
}

function roundUp(minutesAhead: number) {
  const d = new Date(Date.now() + minutesAhead * 60000);
  d.setSeconds(0, 0);
  d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15);
  return d;
}

/** The Book tab: "Where to?" (any address) by default, or the test-place form. */
export function BookScreen() {
  const [testPlaces, setTestPlacesState] = useState(wantsTestPlaces());
  return testPlaces
    ? <TestPlaceBook onWhereTo={() => { setTestPlaces(false); setTestPlacesState(false); }} />
    : <WhereTo onTestPlaces={() => setTestPlacesState(true)} />;
}

function TestPlaceBook({ onWhereTo }: { onWhereTo: () => void }) {
  const { api, conn, toast, refresh, setTab } = useApp();
  const pilot = conn.mode === "pilot";
  const [service, setService] = useState<"airport" | "city">("airport");
  const [toAirport, setToAirport] = useState<"to" | "from">("to");
  const [airport, setAirport] = useState("IAH");
  const [area, setArea] = useState("Katy");
  const [cityTo, setCityTo] = useState("Downtown");
  const [fromPoint, setFromPoint] = useState<string | null>(null);
  const [toPoint, setToPoint] = useState<string | null>(null);
  const [pickup, setPickup] = useState(() => roundUp(120));
  const [now, setNow] = useState(true);
  const [round, setRound] = useState(false);
  const [back, setBack] = useState(() => roundUp(8 * 60));
  const [vehicle, setVehicle] = useState("SEDAN");
  const [seats, setSeats] = useState(1);
  const [bags, setBags] = useState(1);
  const [child, setChild] = useState(0);
  const [wheelchair, setWheelchair] = useState(false);
  const [comfort, setComfort] = useState(NO_COMFORT);
  const [stops, setStops] = useState<Stop[]>([]);
  const [share, setShare] = useState<ShareStops>(0);
  const [fallback, setFallback] = useState<Fallback>("RIDE_ALONE");
  const [extras, setExtras] = useState(false);
  const [payWith, setPayWith] = useState<PayWith>("EITHER");
  const [driverPick, setDriverPick] = useState<DriverPick>({ driver: "", policy: "FIRST" });
  const [flight, setFlight] = useState<FlightPick>(newFlight);

  const airportAreas = Object.keys(DATA.routes[airport] ?? {});
  const fromArea = service === "city" ? area : toAirport === "to" ? area : airport;
  const toArea = service === "city" ? cityTo : toAirport === "to" ? airport : area;
  const est = estimate(fromArea, toArea);
  const fromPlaces = placesIn(fromArea);
  const toPlaces = placesIn(toArea);
  const origin = fromPlaces.find((p) => p.id === fromPoint)?.id ?? fromPlaces[0]?.id;
  const destination = toPlaces.find((p) => p.id === toPoint)?.id ?? toPlaces[0]?.id;
  const vehicles = pilot ? Object.keys(DATA.capacity) : ["SEDAN"];

  // Ride now (PAX-11): city rides only; pickup in about ten minutes.
  const rideNow = service === "city" && now;
  const pickupAt = () => (rideNow ? new Date(Math.ceil((Date.now() + 10 * 60000) / 60000) * 60000) : pickup);
  const problem = useMemo(() => {
    if (!est) return "That route isn't served yet. Choose another area.";
    if (!rideNow && pickup.getTime() <= Date.now()) return "Choose a pickup time in the future.";
    if (round && back.getTime() < pickupAt().getTime() + est[1] * 60000) return `The return must start after the first ride ends (about ${est[1]} min).`;
    if (round && back.getTime() > Date.now() + 30 * DAY_MS) return "Choose a return within 30 days.";
    if (bags > maxBags(vehicle, seats)) return `A ${VEHICLE_NAMES[vehicle]} fits ${maxBags(vehicle, seats)} bags with ${count(seats, "rider")}.`;
    if (wheelchair && !WHEELCHAIR_VEHICLES.includes(vehicle)) return "Wheelchair-accessible rides need an XL or SUV.";
    if (!pilot && service === "airport" && toAirport === "from" && !flight.found && !flight.landed) return "Add your flight first: we track it for your pickup.";
    return null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [est, pickup, round, back, bags, vehicle, seats, wheelchair, rideNow, flight, service, toAirport]);

  async function submit() {
    const command: Record<string, unknown> = {
      origin_id: origin, destination_id: destination, pickup_at: pickupAt().toISOString(),
      return_at: round ? back.toISOString() : null, vehicle, seats, bags, pay_with: pilot ? "IN_APP" : payWith, ...(pilot ? {} : driverFields(driverPick)),
      ...(!pilot && service === "airport" && toAirport === "from" ? flightField(flight) : {}), ...comfortField(comfort),
    };
    if (pilot && (child || wheelchair || stops.length)) {
      command.experience = { stops, child_seats: child, wheelchair_accessible: wheelchair, preferred_driver_id: null, preferred_policy: "ANY" };
    }
    // Same details, same key: a retry after a lost answer can't book twice.
    const action = "itinerary:" + JSON.stringify(command);
    try {
      const booked = await api.post<{ ride_ids: string[] }>("/itineraries", { request_id: api.keyFor(action), ...command });
      api.forget(action);
      const sharing = !pilot && share > 0 && !child && !wheelchair && !stops.length;
      if (sharing) {
        for (const rid of booked.ride_ids) {
          await api.post("/requests/{id}/share-ride", { max_stops: share, if_no_match: fallback }, { id: rid, action: `share-ride:${rid}:${share}` });
        }
      }
      toast((round ? "Both rides requested. Offers will appear in Trips." : "Ride requested. Offers will appear in Trips.") +
        (sharing ? " We're also looking for a rider to share with." : ""));
      setTab("trips");
    } catch (e) {
      const err = e as Error & { status?: number };
      if (err.status && err.status < 500) api.forget(action);
      toast(err.status === 0 ? "We couldn't confirm the booking. Check Trips before changing anything; tapping again is safe." : err.message, true);
    } finally {
      refresh();
    }
  }

  const areaOptions = (list: string[]) => list.map((a) => [a, a] as [string, string]);

  return (
    <View style={{ gap: 16 }}>
      <H1>Book a ride</H1>
      <Segmented label="Service" value={service} onChange={setService} options={[["airport", "Airport"], ["city", "City ride"]]} />
      {service === "airport" ? <FlashBanner chosen={(l) => toAirport === "from" && airport === l.airport && area === l.zone}
        onUse={(l) => { setToAirport("from"); setAirport(l.airport); setArea(l.zone); setRound(false); setFromPoint(null); setToPoint(null); setPickup(new Date(l.earliest_pickup_at)); setFlight({ ...newFlight(), landed: true }); }} /> : null}
      <Card>
        {service === "airport" ? (
          <>
            <Segmented label="Direction" value={toAirport} onChange={setToAirport} options={[["to", "To the airport"], ["from", "From the airport"]]} />
            <Label>Airport</Label>
            <Choices label="Airport" value={airport} onChange={(a) => { setAirport(a); if (!(area in (DATA.routes[a] ?? {}))) setArea(Object.keys(DATA.routes[a])[0]); }}
              options={Object.entries(AIRPORT_NAMES).map(([k, v]) => [k, `${k} · ${v}`] as [string, string])} />
            <Label>{toAirport === "to" ? "Pickup area" : "Drop-off area"}</Label>
            <Choices label="Area" value={area} onChange={setArea} options={areaOptions(airportAreas)} />
          </>
        ) : (
          <>
            <Label>From</Label>
            <Choices label="From area" value={area} onChange={(a) => { setArea(a); if (a === cityTo) setCityTo(cityAreas().find((x) => x !== a)!); }}
              options={areaOptions(cityAreas())} />
            <Label>To</Label>
            <Choices label="To area" value={cityTo} onChange={setCityTo} options={areaOptions(cityAreas().filter((a) => a !== area))} />
          </>
        )}
        <Label>Pickup point · {fromArea}</Label>
        <Choices label="Pickup point" value={origin ?? ""} onChange={setFromPoint} options={fromPlaces.map((p) => [p.id, p.label] as [string, string])} />
        <Label>Drop-off point · {toArea}</Label>
        <Choices label="Drop-off point" value={destination ?? ""} onChange={setToPoint} options={toPlaces.map((p) => [p.id, p.label] as [string, string])} />
        {est ? <Muted>About {miles(est[0])} · {est[1]} min drive</Muted> : null}
      </Card>

      <Card>
        {service === "city" ? (
          <Segmented label="When" value={now ? "now" : "later"} onChange={(v) => setNow(v === "now")}
            options={[["now", "Now"], ["later", "Schedule"]]} />
        ) : null}
        {rideNow ? <Muted>Pickup in about 10 minutes. Nearby drivers are invited right away.</Muted>
          : <TimePicker label="Pickup" value={pickup} onChange={setPickup} />}
        <Segmented label="Trip type" value={round ? "round" : "one"} onChange={(v) => setRound(v === "round")}
          options={[["one", "One way"], ["round", "Round trip"]]} />
        {round ? <TimePicker label="Return pickup" value={back} onChange={setBack} days={30} /> : null}
      </Card>

      <Card>
        {vehicles.length > 1 ? (
          <>
            <Label>Vehicle</Label>
            <Choices label="Vehicle" value={vehicle} options={vehicles.map((v) => [v, `${VEHICLE_NAMES[v]} · up to ${maxSeats(v)}`] as [string, string])}
              onChange={(v) => { setVehicle(v); setSeats(Math.min(seats, maxSeats(v))); }} />
          </>
        ) : <Muted small>Quick demo rides use sedans. Test accounts can choose larger cars and extras.</Muted>}
        <Row>
          <Stepper label="Riders" value={seats} min={1} max={maxSeats(vehicle)} unit={["rider", "riders"]} onChange={(n) => { setSeats(n); setBags(Math.min(bags, maxBags(vehicle, n))); }} />
          <Stepper label="Bags" value={bags} min={0} max={maxBags(vehicle, seats)} unit={["bag", "bags"]} onChange={setBags} />
        </Row>
        {pilot ? (
          <Pressable accessibilityRole="button" accessibilityState={{ expanded: extras }} onPress={() => setExtras(!extras)}>
            <Text style={{ color: C.info, fontWeight: "700", fontSize: 15 }}>{extras ? "▾" : "▸"} Extras: child seats, wheelchair, stops</Text>
          </Pressable>
        ) : null}
        {pilot && extras ? (
          <View style={{ gap: 10 }}>
            <Stepper label="Child seats" value={child} min={0} max={Math.min(2, seats)} unit={["child seat", "child seats"]} onChange={setChild} />
            <Segmented label="Wheelchair accessible" value={wheelchair ? "yes" : "no"} onChange={(v) => setWheelchair(v === "yes")}
              options={[["no", "No wheelchair"], ["yes", "Wheelchair accessible"]]} />
            {stops.map((stop, i) => (
              <View key={i} style={{ gap: 6 }}>
                <Label>Stop {i + 1}</Label>
                <Choices label={`Stop ${i + 1} kind`} value={stop.kind} options={Object.entries(STOP_NAMES) as [Stop["kind"], string][]}
                  onChange={(kind) => setStops(stops.map((x, j) => (j === i ? { ...x, kind } : x)))} />
                <Choices label={`Stop ${i + 1} minutes`} value={String(stop.minutes)}
                  options={["5", "10", "15", "20", "25", "30"].map((m) => [m, m + " min"] as [string, string])}
                  onChange={(m) => setStops(stops.map((x, j) => (j === i ? { ...x, minutes: Number(m) } : x)))} />
                <Button kind="danger" label={`Remove stop ${i + 1}`} onPress={() => setStops(stops.filter((_, j) => j !== i))} />
              </View>
            ))}
            {stops.length < 2 ? <Button kind="ghost" label="Add a stop on the way" onPress={() => setStops([...stops, { kind: "FOOD", minutes: 15 }])} /> : null}
          </View>
        ) : null}
      </Card>

      {pilot ? null : <Card><ShareChoice stops={share} setStops={setShare} fallback={fallback} setFallback={setFallback} privateOnly={!!(child || wheelchair || stops.length)} /></Card>}
      <Card><ComfortChoice value={comfort} onChange={setComfort} /></Card>
      {problem ? <Banner kind="warn">{problem}</Banner> : null}
      {pilot ? null : <Card><PayChoice value={payWith} onChange={setPayWith} /><DriverChoice value={driverPick} onChange={setDriverPick} /></Card>}
      {!pilot && service === "airport" && toAirport === "from" ? <Card><FlightBox value={flight} onChange={setFlight} airport={airport} setPickup={(d) => { setNow(false); setPickup(d); }} /></Card> : null}
      <StickyBar trip={est ? `About ${miles(est[0])} · ${est[1]} min drive` : null}>
        <Button kind="accent" testID="request-offers" label={round ? "Request offers for both rides" : rideNow ? "Find a driver now" : "Request offers"} onPress={submit} disabled={!!problem} />
      </StickyBar>
      <Muted small>Nearby drivers send private offers. You choose one. Nothing is charged in test mode.{round ? ` Return at ${clock(back.toISOString())}.` : ""}</Muted>
      <Button kind="ghost" label="How fares work" onPress={() => Linking.openURL((conn.baseUrl || (globalThis as { location?: { origin: string } }).location?.origin || "") + "/rates")} />
      <Button kind="ghost" label="Search any address instead" onPress={onWhereTo} />
    </View>
  );
}
