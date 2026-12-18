// SPDX-License-Identifier: AGPL-3.0-only
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { AppState } from "react-native";
import type { Api, Connection, Role } from "./api/client";

export type Ctx = {
  api: Api;
  conn: Connection;
  role: Role;
  toast: (message: string, error?: boolean) => void;
  /** Bump to make every screen reload now (after an action). */
  refresh: () => void;
  tick: number;
  setTab: (tab: string) => void;
};

export const AppCtx = createContext<Ctx | null>(null);

export function useApp(): Ctx {
  const ctx = useContext(AppCtx);
  if (!ctx) throw new Error("AppCtx missing");
  return ctx;
}

/** Load data now, on every refresh, and every 5 seconds while the app is in front. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = []) {
  const { tick } = useApp();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);
  const run = useCallback(async () => {
    const seq = ++latest.current;
    try {
      const value = await load();
      if (seq === latest.current) {
        setData(value);
        setError(null);
      }
    } catch (e) {
      if (seq === latest.current) setError((e as Error).message);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => {
    run();
  }, [run, tick]);
  useEffect(() => {
    let active = AppState.currentState !== "background";
    const sub = AppState.addEventListener("change", (s) => { active = s === "active"; if (active) run(); });
    const timer = setInterval(() => { if (active) run(); }, 5000);
    return () => { clearInterval(timer); sub.remove(); };
  }, [run]);
  return { data, error, reload: run };
}

/** Wrap an action: run it, show any error, then refresh everything. */
export function useAct() {
  const { toast, refresh } = useApp();
  return useCallback((fn: () => Promise<unknown>, done?: string) => async () => {
    try {
      await fn();
      if (done) toast(done);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      refresh();
    }
  }, [toast, refresh]);
}
