// SPDX-License-Identifier: AGPL-3.0-only
// Continue with Google / Apple (#126). Test providers only: the "provider page" stands in for
// Google's or Apple's own screen, and the server checks the signed token it returns like a real one.
import React, { useEffect, useState } from "react";
import { Api, type Connection, type Session } from "../api/client";
import type { components } from "../api/schema";
import { Banner, Button, Card, Field, H2, Muted, Segmented } from "../ui";

type Providers = components["schemas"]["SignInProviders"];
type Attempt = components["schemas"]["ProviderAttempt"];
type Page = components["schemas"]["ProviderPage"];
type Methods = components["schemas"]["SignInMethods"];
type Provider = "google" | "apple";

const PEOPLE: [string, string][] = [["test-rider-1", "Test Rider One"], ["test-rider-2", "Test Rider Two"], ["test-rider-3", "Test Rider Three"]];
const label = (p: Provider) => (p === "apple" ? "Apple" : "Google");

// The stand-in for the provider's own screen.
function ProviderPage({ api, attempt, onDone }: { api: Api; attempt: Attempt; onDone: (page: Page | null) => void }) {
  const choose = async (person: string, consent: boolean) => {
    const page = await api.post<Page>("/auth/provider/synthetic", { provider: attempt.provider, nonce: attempt.nonce, test_user: person, consent });
    onDone(page.outcome === "AUTHORIZED" ? page : null);
  };
  return (
    <Card>
      <H2>{`Test ${label(attempt.provider)} sign-in`}</H2>
      <Muted small>{`This stands in for ${label(attempt.provider)}'s own screen. No real ${label(attempt.provider)} account is used.`}</Muted>
      {PEOPLE.map(([id, name]) => <Button key={id} kind="ghost" label={`Continue as ${name}`} testID={`person-${id}`} onPress={() => choose(id, true)} />)}
      <Button kind="ghost" label="Cancel" testID="provider-cancel" onPress={() => choose(PEOPLE[0][0], false)} />
    </Card>
  );
}

export function ProviderButtons({ conn, baseUrl, onSession }: { conn: Connection; baseUrl: string; onSession: (s: Session) => void }) {
  const api = new Api({ ...conn, baseUrl, session: null });
  const [providers, setProviders] = useState<Providers | null>(null);
  const [terms, setTerms] = useState<"no" | "yes">("no");
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => { api.get<Providers>("/auth/providers").then(setProviders).catch(() => setProviders(null)); }, [baseUrl]);
  if (!providers || !providers.providers.length) return null;

  const start = async (provider: Provider) => {
    setMessage(null);
    try { setAttempt(await api.post<Attempt>("/auth/provider/start", { provider, purpose: "SIGN_IN" })); }
    catch (e) { setMessage((e as Error).message); }
  };
  const finish = async (page: Page | null) => {
    const a = attempt!;
    setAttempt(null);
    if (!page) { setMessage("Sign-in cancelled. Nothing was shared."); return; }
    try {
      const body: Record<string, unknown> = { provider: a.provider, state: a.state, id_token: page.id_token };
      if (terms === "yes") body.terms_version = providers.terms_version;
      if (page.user?.name) body.name = page.user.name;
      onSession(await api.post<Session>("/auth/provider/exchange", body));
    } catch (e) { setMessage((e as Error).message); }
  };
  if (attempt) return <ProviderPage api={api} attempt={attempt} onDone={(p) => { finish(p).catch(() => {}); }} />;
  return (
    <Card>
      {providers.providers.map((p) => (
        <Button key={p.provider} kind="ghost" label={`Continue with ${p.label}`} testID={`provider-${p.provider}`}
          disabled={!p.available} onPress={() => start(p.provider)} />
      ))}
      <Muted small>{providers.providers[0].note}</Muted>
      <Segmented label="New here?" value={terms} onChange={setTerms}
        options={[["no", "Not yet agreed"], ["yes", "I agree to the test terms"]]} />
      <Muted small>{`Terms and privacy notice: ${providers.terms_version}`}</Muted>
      {message ? <Banner kind="warn">{message}</Banner> : null}
    </Card>
  );
}

// Signed-in riders: the ways to sign in, add or remove Google / Apple, and the name drivers see.
export function SignInMethods({ conn, onSession }: { conn: Connection; onSession: (s: Session) => void }) {
  const api = new Api(conn);
  const [m, setM] = useState<Methods | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [name, setName] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => { api.get<Methods>("/auth/methods").then((d) => { setM(d); setName(d.display_name ?? ""); }).catch(() => setM(null)); }, [conn.session?.token]);
  if (!m) return null;
  const run = async (fn: () => Promise<Methods>, done?: string) => {
    setMessage(null);
    try { setM(await fn()); if (done) setMessage(done); } catch (e) { setMessage((e as Error).message); }
  };
  if (attempt) {
    return <ProviderPage api={api} attempt={attempt} onDone={(page) => {
      const a = attempt;
      setAttempt(null);
      if (!page) { setMessage("Cancelled. Nothing was added."); return; }
      run(() => api.post<Methods>("/auth/provider/link", { provider: a.provider, state: a.state, id_token: page.id_token }), "Added. You can now sign in with it.");
    }} />;
  }
  return (
    <Card>
      <H2>Ways to sign in</H2>
      <Field label="Name shown to drivers" value={name} onChangeText={setName} maxLength={60} />
      <Button kind="ghost" label="Save name" disabled={!name.trim()} onPress={() => run(async () => {
        const d = await api.post<Methods>("/auth/profile", { name });
        if (conn.session) onSession({ ...conn.session, account: { ...conn.session.account, display_name: d.display_name } });
        return d;
      }, "Name saved")} />
      {m.password ? <Muted>Username and password</Muted> : null}
      {m.text_code ? <Muted>Phone code</Muted> : null}
      {(["google", "apple"] as Provider[]).map((p) => {
        const linked = m.providers.find((x) => x.provider === p);
        return linked ? (
          <React.Fragment key={p}>
            <Muted>{`${label(p)} · ${linked.account_hint ?? ""}`}</Muted>
            {m.can_unlink ? <Button kind="ghost" label={`Remove ${label(p)}`} onPress={() => run(() => api.post<Methods>("/auth/provider/unlink", { provider: p }))} />
              : <Muted small>Your only way in</Muted>}
          </React.Fragment>
        ) : (
          <Button key={p} kind="ghost" label={`Add ${label(p)}`} testID={`link-${p}`} onPress={async () => {
            try { setAttempt(await api.post<Attempt>("/auth/provider/start", { provider: p, purpose: "LINK" })); }
            catch (e) { setMessage((e as Error).message); }
          }} />
        );
      })}
      <Muted small>Adding or removing one works within 10 minutes of signing in. Test sign-in only.</Muted>
      {message ? <Banner>{message}</Banner> : null}
    </Card>
  );
}
