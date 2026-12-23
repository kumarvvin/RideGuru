// SPDX-License-Identifier: AGPL-3.0-only
// RideGuru rider and driver app (React Native + Expo). Synthetic test data only.
import { StatusBar } from "expo-status-bar";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Pressable, ScrollView, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";
import { Api, DEMO_IDENTITIES, roleOf, type Connection } from "./src/api/client";
import { AppCtx, type Ctx } from "./src/app-context";
import { AccountScreen, defaultBaseUrl } from "./src/screens/Account";
import { BookScreen } from "./src/screens/Book";
import { EarningsScreen, RidesScreen, TodayScreen } from "./src/screens/Drive";
import { TripsScreen } from "./src/screens/Trips";
import { CalendarScreen } from "./src/screens/Business";
import { C, Text } from "./src/ui";
import { Icon } from "./src/icons";

const TAB_ICONS: Record<string, string> = { book: "search", trips: "list", account: "user", today: "sun", rides: "route", calendar: "calendar", earnings: "trend" };
import { tr } from "./src/i18n";
import { STAGING } from "./src/staging";

const TABS = {
  rider: [["book", "Book"], ["trips", "Trips"], ["account", "Account"]],
  driver: [["today", "Today"], ["rides", "Rides"], ["calendar", "Calendar"], ["earnings", "Earnings"], ["account", "Account"]],
} as const;

const STORE = "rg.mobile.connection";

// Keep the connection between visits on the web; phones start fresh (no extra storage dependency).
function loadConnection(): Connection {
  const fallback: Connection = { baseUrl: defaultBaseUrl(), mode: STAGING ? "pilot" : "demo", actor: "rider-a", session: null };
  try {
    const raw = STAGING ? globalThis.sessionStorage?.getItem("rg.stage.mobile") : globalThis.localStorage?.getItem(STORE);
    if (STAGING) return { ...fallback, session: raw ? JSON.parse(raw).session : null };
    return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
  } catch {
    return fallback;
  }
}

function saveConnection(c: Connection) {
  try {
    if (STAGING) globalThis.sessionStorage?.setItem("rg.stage.mobile", JSON.stringify({ session: c.session }));
    else globalThis.localStorage?.setItem(STORE, JSON.stringify(c));
  } catch {
    /* private browsing: keep it in memory */
  }
}

export default function App() {
  const [conn, setConnState] = useState<Connection>(loadConnection);
  const [tab, setTab] = useState<string>("book");
  const [tick, setTick] = useState(0);
  const [toastMsg, setToastMsg] = useState<{ text: string; error: boolean } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);

  const setConn = useCallback((c: Connection) => {
    setConnState(c);
    saveConnection(c);
  }, []);
  const role = roleOf(conn);
  const api = useMemo(() => new Api(conn, () => setConn({ ...conn, session: null })), [conn, setConn]);
  // Driver businesses are in the quick demo only for now.
  const tabs = role ? TABS[role].filter(([k]) => k !== "calendar" || conn.mode === "demo") : [["account", "Account"] as const];
  const current = tabs.some(([k]) => k === tab) ? tab : tabs[0][0];

  const toast = useCallback((text: string, error = false) => {
    setToastMsg({ text, error });
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setToastMsg(null), error ? 6000 : 3500);
  }, []);
  const refresh = useCallback(() => setTick((t) => t + 1), []);
  const go = useCallback((t: string) => { setTab(t); scroll.current?.scrollTo({ y: 0, animated: false }); }, []);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const who = conn.mode === "demo"
    ? DEMO_IDENTITIES.find((d) => d.id === conn.actor)?.label ?? conn.actor
    : conn.session ? conn.session.account.username : "Signed out";

  const ctx: Ctx | null = role ? { api, conn, role, toast, refresh, tick, setTab: go } : null;
  const screen = !ctx || current === "account" ? <AccountScreen conn={conn} onChange={(c) => { setConn(c); refresh(); }} />
    : current === "book" ? <BookScreen />
    : current === "trips" ? <TripsScreen />
    : current === "today" ? <TodayScreen />
    : current === "rides" ? <RidesScreen />
    : current === "calendar" ? <CalendarScreen />
    : <EarningsScreen />;

  return (
    <SafeAreaProvider>
      <SafeAreaView style={{ flex: 1, backgroundColor: C.bg }} edges={["top"]}>
        <StatusBar style="light" />
        <View style={{ flexDirection: "row", alignItems: "center", paddingHorizontal: 16, paddingVertical: 12, gap: 8, borderBottomWidth: 1, borderBottomColor: "#1a2336" }}>
          <Text accessibilityRole="header" style={{ color: C.white, fontSize: 22, fontWeight: "800" }}>
            {"Ride"}<Text style={{ color: C.accent }}>{"Guru"}</Text>
            {role === "driver" ? <Text style={{ color: "#c7d2fe", fontSize: 13, fontWeight: "700" }}>  Driver</Text> : null}
          </Text>
          <Pressable accessibilityRole="button" accessibilityLabel={"Account: " + who} onPress={() => go("account")}
            style={{ marginLeft: "auto", backgroundColor: C.surface, borderWidth: 1, borderColor: "#2a3650", borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 }}>
            <Text style={{ color: C.white, fontWeight: "600" }}>{who}</Text>
          </Pressable>
        </View>
        <View style={{ flex: 1, backgroundColor: C.bg }}>
          <ScrollView ref={scroll} contentContainerStyle={{ padding: 16, paddingBottom: 32, maxWidth: 640, width: "100%", alignSelf: "center" }}
            keyboardShouldPersistTaps="handled">
            {ctx ? <AppCtx.Provider value={ctx}>{screen}</AppCtx.Provider> : screen}
          </ScrollView>
          {toastMsg ? (
            <View accessibilityLiveRegion="polite" accessibilityRole="alert" testID="toast"
              style={{ position: "absolute", left: 16, right: 16, top: 10, backgroundColor: toastMsg.error ? C.dangerBg : "#1b2436", borderWidth: 1, borderColor: toastMsg.error ? "#7f1d33" : "#2f3b57", borderRadius: 14, padding: 14 }}>
              <Text style={{ color: C.white, fontSize: 15 }}>{toastMsg.text}</Text>
            </View>
          ) : null}
        </View>
        <SafeAreaView edges={["bottom"]} style={{ backgroundColor: "rgba(11,15,26,0.92)" }}>
          <View accessibilityRole="tablist" style={{ flexDirection: "row", borderTopWidth: 1, borderTopColor: "#1e2940" }}>
            {tabs.map(([k, label]) => (
              <Pressable key={k} accessibilityRole="tab" accessibilityState={{ selected: current === k }} accessibilityLabel={tr(label)}
                onPress={() => go(k)} style={{ flex: 1, minHeight: 60, alignItems: "center", justifyContent: "center", gap: 2 }}>
                <Icon name={TAB_ICONS[k] ?? "list"} size={22} color={current === k ? "#7dd3fc" : C.muted} />
                <Text style={{ color: current === k ? C.white : C.muted, fontWeight: current === k ? "800" : "600", fontSize: 12 }}>{label}</Text>
                {current === k ? <View style={{ height: 3, width: 28, backgroundColor: C.glowB, borderRadius: 2, marginTop: 4, shadowColor: "#818cf8", shadowOpacity: 0.8, shadowRadius: 6 }} /> : null}
              </Pressable>
            ))}
          </View>
        </SafeAreaView>
      </SafeAreaView>
    </SafeAreaProvider>
  );
}
