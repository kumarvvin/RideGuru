// SPDX-License-Identifier: AGPL-3.0-only
// Choose the server and who you are: demo identities or a signed-in test account.
import { STAGING } from "../staging";
import { BlockedCard } from "./Blocks";
import React, { useContext, useState } from "react";
import { Platform, View } from "react-native";
import { Api, DEMO_IDENTITIES, type Connection, type Mode, type Session } from "../api/client";
import type { components } from "../api/schema";

type PhoneChallenge = components["schemas"]["PhoneChallenge"];
import { Banner, Button, Card, Choices, Field, H1, H2, Muted, Segmented } from "../ui";
import { mapMode, setMapMode, type MapMode } from "../geo";
import { getLang, setLang, type Lang } from "../i18n";
import { AppCtx } from "../app-context";
import { TravelCard } from "./Travel";
import { EmergencyCard } from "./Emergency";
import { CasesCard } from "./Cases";
import { ProviderButtons, SignInMethods } from "./ProviderSignIn";

export function defaultBaseUrl() {
  // On the web the app is served by the RideGuru server itself; on a phone, type the computer's address.
  return Platform.OS === "web" ? "" : "http://192.168.1.10:8081";
}

export function AccountScreen({ conn, onChange }: { conn: Connection; onChange: (c: Connection) => void }) {
  const [baseUrl, setBaseUrl] = useState(conn.baseUrl);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [creating, setCreating] = useState<"rider" | "driver" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [method, setMethod] = useState<"phone" | "password">(STAGING ? "password" : "phone");
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [challenge, setChallenge] = useState<PhoneChallenge | null>(null);
  const [phoneRole, setPhoneRole] = useState<"rider" | "driver">("rider");
  const [street, setStreet] = useState<MapMode>(mapMode());
  const signedIn = !!useContext(AppCtx);

  const setMode = (mode: Mode) => onChange({ ...conn, mode, baseUrl, session: null });

  async function signIn() {
    setError(null);
    const api = new Api({ ...conn, baseUrl, session: null });
    try {
      if (creating) {
        await api.post("/auth/register", { username, password, role: creating === "driver" ? "driver" : "passenger" });
      }
      const session = await api.post<Session>("/auth/login", { username, password });
      setPassword("");
      onChange({ ...conn, baseUrl, session });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function sendCode() {
    setError(null);
    try {
      setChallenge(await new Api({ ...conn, baseUrl, session: null }).post<PhoneChallenge>("/auth/phone/start", { phone }));
      setCode("");
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function verifyCode() {
    if (!challenge) return;
    setError(null);
    try {
      const session = await new Api({ ...conn, baseUrl, session: null }).post<Session>("/auth/phone/verify",
        { challenge_id: challenge.challenge_id, code, role: phoneRole === "driver" ? "driver" : "passenger" });
      setChallenge(null);
      onChange({ ...conn, baseUrl, session });
    } catch (e) {
      setError((e as Error).message);
      setCode("");
      if (/expired|Too many/.test((e as Error).message)) setChallenge(null);
    }
  }

  return (
    <View style={{ gap: 16 }}>
      <H1>Account</H1>
      <Banner kind="warn">Test mode. Use invented names only. No real rides, payments or personal details.</Banner>
      {!STAGING ? <Card>
        <H2>Server</H2>
        <Field label="RideGuru server address" value={baseUrl} onChangeText={setBaseUrl} autoCapitalize="none"
          autoCorrect={false} keyboardType="url" placeholder={Platform.OS === "web" ? "This site" : "http://192.168.1.10:8081"}
          onBlur={() => onChange({ ...conn, baseUrl })} />
        <Muted small>Demo server: port 8081. Signed-in server: port 8082. See mobile/README.md.</Muted>
        <Segmented label="Mode" value={conn.mode} onChange={setMode}
          options={[["demo", "Quick demo"], ["pilot", "Test accounts"]]} />
      </Card> : null}
      {signedIn ? <CasesCard /> : null}
      {signedIn ? <EmergencyCard /> : null}
      {signedIn && !(conn.mode === "demo" ? conn.actor.startsWith("driver") : conn.session?.account.role === "driver") ? <BlockedCard /> : null}
      {signedIn ? <TravelCard /> : null}
      <Card>
        <H2>Language</H2>
        <Segmented label="Language" value={getLang()} onChange={(v: Lang) => { setLang(v); onChange({ ...conn }); }}
          options={[["en", "English"], ["es", "Español"]]} />
      </Card>
      <Card>
        <H2>Street map</H2>
        <Segmented label="Street map" value={street} onChange={(v: MapMode) => { setMapMode(v); setStreet(v); }}
          options={STAGING ? [["off", "Drawing"], ["local", "Local map"]] : Platform.OS === "web" ? [["off", "Drawing"], ["local", "Local map"], ["on", "OSM pictures"]] : [["off", "Off"], ["on", "On"]]} />
        <Muted small>Local map uses synthetic test streets or a configured local tile server. OSM pictures share the trip area with OpenStreetMap.</Muted>
      </Card>
      {conn.mode === "demo" ? (
        <Card>
          <H2>Who are you?</H2>
          <Choices label="Demo identity" value={conn.actor} onChange={(actor) => onChange({ ...conn, actor, baseUrl })}
            options={DEMO_IDENTITIES.map((d) => [d.id, d.label] as [string, string])} />
          <Muted small>Switch between a rider and a driver to try both sides of a ride.</Muted>
        </Card>
      ) : conn.session ? (
        <Card>
          <H2>Signed in</H2>
          <Muted>{conn.session.account.display_name || conn.session.account.username} · {conn.session.account.role === "driver" ? "Driver" : "Rider"}</Muted>
          <Button kind="ghost" label="Sign out" onPress={async () => {
            try { await new Api(conn).post("/auth/logout", {}); } catch { /* signing out locally is enough */ }
            onChange({ ...conn, session: null });
          }} />
          {conn.session.account.role === "passenger" ? <SignInMethods conn={conn} onSession={(session) => onChange({ ...conn, session })} /> : null}
          <DeleteAccount conn={conn} onDeleted={() => onChange({ ...conn, session: null })} />
        </Card>
      ) : method === "phone" && !creating ? (
        <>
        <ProviderButtons conn={conn} baseUrl={baseUrl} onSession={(session) => onChange({ ...conn, baseUrl, session })} />
        <Card>
          <H2>Sign in</H2>
          <Segmented label="Sign in with" value={method} onChange={setMethod} options={[["phone", "Phone code"], ["password", "Username"]]} />
          {!challenge ? (
            <>
              <Field label="Phone number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" autoComplete="tel"
                placeholder="(713) 555-0123" />
              <Muted small>Test mode: use any area code with 555-0100 to 555-0199. No text is sent.</Muted>
              {error ? <Banner kind="warn">{error}</Banner> : null}
              <Button label="Text me a code" onPress={sendCode} disabled={phone.replace(/\D/g, "").length < 10} />
            </>
          ) : (
            <>
              <Muted>We sent a code to {challenge.phone_hint}.</Muted>
              <Banner>{`Test mode: no text is sent. Your code is ${challenge.sandbox_code}.`}</Banner>
              <Field label="6-digit code" value={code} onChangeText={(t) => setCode(t.replace(/\D/g, "").slice(0, 6))}
                keyboardType="number-pad" autoComplete="sms-otp" textContentType="oneTimeCode" />
              {challenge.new_account ? (
                <Segmented label="Account type" value={phoneRole} onChange={setPhoneRole}
                  options={[["rider", "I'm a rider"], ["driver", "I'm a driver"]]} />
              ) : null}
              {error ? <Banner kind="warn">{error}</Banner> : null}
              <Button label={challenge.new_account ? "Create account" : "Sign in"} onPress={verifyCode} disabled={code.length !== 6} />
              <Button kind="ghost" label="Use a different number" onPress={() => { setChallenge(null); setError(null); }} />
            </>
          )}
          <Button kind="ghost" label="Create a test account" onPress={() => setCreating("rider")} />
        </Card>
        </>
      ) : (
        <Card>
          <H2>{creating ? "Create a test account" : "Sign in"}</H2>
          {!STAGING && !creating ? <Segmented label="Sign in with" value={method} onChange={setMethod} options={[["phone", "Phone code"], ["password", "Username"]]} /> : null}
          {creating ? (
            <Segmented label="Account type" value={creating} onChange={setCreating}
              options={[["rider", "I'm a rider"], ["driver", "I'm a driver"]]} />
          ) : null}
          <Field label="Test username" value={username} onChangeText={setUsername} autoCapitalize="none" autoCorrect={false} />
          <Field label="Test password (12+ characters)" value={password} onChangeText={setPassword} secureTextEntry />
          {error ? <Banner kind="warn">{error}</Banner> : null}
          <Button label={creating ? "Create account" : "Sign in"} onPress={signIn}
            disabled={username.length < 3 || password.length < 12} />
          {!STAGING ? <Button kind="ghost" label={creating ? "I already have an account" : "Create a test account"}
            onPress={() => setCreating(creating ? null : "rider")} /> : null}
        </Card>
      )}
    </View>
  );
}

// #89: delete my account. Refused while a ride is booked or under way, or money is owed.
function DeleteAccount({ conn, onDeleted }: { conn: Connection; onDeleted: () => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  if (!open) return <Button kind="ghost" testID="delete-account" label="Delete my account" onPress={() => setOpen(true)} />;
  return (
    <View style={{ gap: 8 }}>
      <Muted small>This removes your sign-in, name, phone link, saved places, contacts and settings. Past rides, payments and safety reports are kept without your name. You can't delete while a ride is booked or under way, or money is owed.</Muted>
      <Field label="Type DELETE to confirm" value={text} onChangeText={setText} autoCapitalize="characters" testID="delete-confirm" />
      {error ? <Banner kind="warn">{error}</Banner> : null}
      <Button kind="danger" label="Delete my account" onPress={async () => {
        try {
          const api = new Api(conn);
          await api.post("/account/delete", { request_id: api.keyFor("delete-account:" + Date.now()), confirm: text.trim() });
          onDeleted();
        } catch (e) { setError((e as Error).message); }
      }} />
    </View>
  );
}
