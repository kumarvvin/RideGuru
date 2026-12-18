// SPDX-License-Identifier: AGPL-3.0-only
// English is the source text; web/i18n/es.json (copied into app-data.json) maps it to
// Spanish. Same rules as tr() in web/app.html: exact text, then patterns, then the
// parts of text joined with " · " or made of several sentences.
import appData from "./data/app-data.json";

export type Lang = "en" | "es";
type Dict = { text: Record<string, string>; patterns: [string, string][] };

const ES = (appData as unknown as { es: Dict }).es;
const PATTERNS = ES.patterns.map(([re, out]) => [new RegExp(re), out] as [RegExp, string]);
const PREF = "rg.mobile.lang";

function initial(): Lang {
  try {
    const saved = globalThis.localStorage?.getItem(PREF);
    if (saved === "en" || saved === "es") return saved;
  } catch {
    /* no storage */
  }
  const locale = Intl.DateTimeFormat().resolvedOptions().locale || "";
  return /^es\b/i.test(locale) ? "es" : "en";
}

let lang: Lang = initial();
export const getLang = () => lang;
export const locale = () => (lang === "es" ? "es-US" : undefined);
export function setLang(next: Lang) {
  lang = next;
  try {
    globalThis.localStorage?.setItem(PREF, next);
  } catch {
    /* memory only */
  }
}

function core(t: string, depth: number): string {
  if (Object.prototype.hasOwnProperty.call(ES.text, t)) return ES.text[t];
  if (depth > 4) return t;
  for (const [re, out] of PATTERNS) {
    const m = t.match(re);
    if (m) return out.replace(/\{(\d)\}/g, (_, i) => core(m[Number(i)] ?? "", depth + 1));
  }
  if (t.includes(" · ")) return t.split(" · ").map((x) => core(x, depth + 1)).join(" · ");
  const sentences = t.split(/(?<=[.!?]) (?=[A-Z¿¡])/);
  if (sentences.length > 1) return sentences.map((x) => core(x, depth + 1)).join(" ");
  if (t.endsWith(".") && !t.endsWith("..")) {
    const bare = core(t.slice(0, -1), depth + 1);
    if (bare !== t.slice(0, -1)) return bare.endsWith(".") ? bare : bare + ".";
  }
  const label = t.match(/^([^:]{1,40}): (.+)$/);
  if (label) return core(label[1], depth + 1) + ": " + core(label[2], depth + 1);
  if (t.includes(", ")) {
    const items = t.split(", ").map((x) => [x, core(x, depth + 1)]);
    if (items.every(([a, b]) => a !== b)) return items.map(([, b]) => b).join(", ");
  }
  return t;
}

/** Translate a piece of English UI text into the chosen language. */
export function tr<T>(text: T): T {
  if (lang === "en" || typeof text !== "string") return text;
  // Pieces between other elements can start or end with a separator: "· 1 rider ·".
  const trimmed = text.trim().replace(/^·\s*/, "").replace(/\s*·$/, "");
  if (!trimmed) return text;
  const start = text.indexOf(trimmed);
  const out = core(trimmed, 0).replace(/(\.m)\.\./g, "$1.");
  return (text.slice(0, start) + out + text.slice(start + trimmed.length)) as unknown as T;
}
