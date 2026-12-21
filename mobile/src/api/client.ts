// SPDX-License-Identifier: AGPL-3.0-only
// Typed client for the RideGuru app API (docs/api/app-openapi.json).
// Synthetic test data only.
import type { components, paths } from "./schema";

export type Ride = components["schemas"]["Ride"];
export type Invitation = components["schemas"]["Invitation"];
export type Offer = components["schemas"]["Offer"];
export type Availability = components["schemas"]["Availability"];
export type Account = components["schemas"]["Account"];
export type Session = components["schemas"]["Session"];
export type GeoResults = components["schemas"]["GeoResults"];

export type Mode = "demo" | "pilot";
export type Role = "rider" | "driver";

export interface Connection {
  baseUrl: string; // e.g. http://192.168.1.20:8081, or "" for the same origin on web
  mode: Mode;
  actor: string; // demo identity: rider-a, rider-b, driver-a, driver-b
  session: Session | null; // signed-in mode
}

export const DEMO_IDENTITIES: { id: string; label: string; role: Role }[] = [
  { id: "rider-a", label: "Rider A", role: "rider" },
  { id: "rider-b", label: "Rider B", role: "rider" },
  { id: "driver-a", label: "Driver A", role: "driver" },
  { id: "driver-b", label: "Driver B", role: "driver" },
  { id: "driver-unverified", label: "New driver (not verified)", role: "driver" },
];

export function roleOf(c: Connection): Role | null {
  if (c.mode === "demo") return DEMO_IDENTITIES.find((d) => d.id === c.actor)?.role ?? null;
  if (!c.session) return null;
  return c.session.account.role === "driver" ? "driver" : c.session.account.role === "passenger" ? "rider" : null;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

type PostPath = { [P in keyof paths]: paths[P] extends { post: unknown } ? P : never }[keyof paths];
type GetPath = { [P in keyof paths]: paths[P] extends { get: unknown } ? P : never }[keyof paths];

function randomKey(): string {
  const bytes = new Uint8Array(16);
  if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return "m" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export class Api {
  // One idempotency key per action until the server gives a definite answer,
  // so a retry after a lost response can never do the action twice.
  private pending = new Map<string, string>();

  constructor(private readonly conn: Connection, private readonly onSignedOut: () => void = () => {}) {}

  keyFor(action: string): string {
    let key = this.pending.get(action);
    if (!key) {
      key = randomKey();
      this.pending.set(action, key);
    }
    return key;
  }

  private headers(): Record<string, string> {
    const h: Record<string, string> = { "Content-Type": "application/json" };
    if (this.conn.mode === "demo") h["X-Demo-Actor"] = this.conn.actor;
    else if (this.conn.session) h.Authorization = "Bearer " + this.conn.session.token;
    return h;
  }

  private async send(method: "GET" | "POST", path: string, body?: object, action?: string): Promise<any> {
    const payload = body && action ? { request_id: this.keyFor(action), ...body } : body;
    let res: Response;
    try {
      res = await fetch(this.conn.baseUrl + path, {
        method,
        headers: this.headers(),
        body: payload ? JSON.stringify(payload) : undefined,
      });
    } catch {
      throw new ApiError("Can't reach RideGuru. Check the server address and your connection.", 0);
    }
    const data = await res.json().catch(() => ({}));
    if (action && res.status < 500) this.pending.delete(action);
    if (res.status === 401 && this.conn.mode === "pilot" && this.conn.session) {
      this.onSignedOut();
      throw new ApiError("Your session ended. Please sign in again.", 401);
    }
    if (!res.ok) throw new ApiError(data.error || "Something went wrong. Please try again.", res.status);
    return data;
  }

  /** GET a contract path. `id` fills {id}. */
  get<T = any>(path: GetPath, id?: string): Promise<T> {
    return this.send("GET", id ? path.replace("{id}", id) : path);
  }

  /** POST a contract path. Pass `action` for writes that need a retry key (request_id). */
  post<T = any>(path: PostPath, body: object, opts: { id?: string; action?: string } = {}): Promise<T> {
    return this.send("POST", opts.id ? path.replace("{id}", opts.id) : path, body, opts.action);
  }

  /** Place search through our own server (GET /geo/api/?q= or /geo/reverse?lat=&lon=).
   *  The phone never calls a map vendor directly, so keys stay on the server. */
  geo(path: "/geo/api/", query: { q: string }): Promise<GeoResults>;
  geo(path: "/geo/reverse", query: { lat: number; lon: number }): Promise<GeoResults>;
  geo(path: "/geo/api/" | "/geo/reverse", query: Record<string, string | number>): Promise<GeoResults> {
    const qs = Object.entries(query).map(([k, v]) => encodeURIComponent(k) + "=" + encodeURIComponent(String(v))).join("&");
    return this.send("GET", path + "?" + qs);
  }

  forget(action: string) {
    this.pending.delete(action);
  }
}
