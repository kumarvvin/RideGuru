// SPDX-License-Identifier: AGPL-3.0-only
// Comfort preferences (backend/comfort.py): requests the driver sees. They never change the price or who gets the ride.
import React, { useState } from "react";
import { Pressable, View } from "react-native";
import type { components } from "../api/schema";
import { C, Chip, MultiChoices, Muted, Segmented, Text } from "../ui";

export type Comfort = components["schemas"]["Comfort"];
export type ComfortPick = { flags: string[]; cabin: "ANY" | "COOL" | "WARM" };
export const NO_COMFORT: ComfortPick = { flags: [], cabin: "ANY" };

const FLAGS: [string, string][] = [["quiet", "Quiet ride"], ["luggage_help", "Help with luggage"], ["pet", "Bringing a pet"], ["extra_trunk", "Extra trunk space"]];
const CABIN_NAMES: Record<string, string> = { COOL: "Cabin cool", WARM: "Cabin warm" };

/** Only what the rider asked for, or nothing at all. */
export function comfortField(p: ComfortPick): { comfort?: Comfort } {
  const out: Record<string, unknown> = {};
  for (const f of p.flags) out[f] = true;
  if (p.cabin !== "ANY") out.cabin = p.cabin;
  return Object.keys(out).length ? { comfort: out as Comfort } : {};
}

export function comfortChips(c?: Comfort | null) {
  if (!c) return [];
  const names = FLAGS.filter(([k]) => (c as Record<string, unknown>)[k]).map(([, n]) => n);
  if (c.cabin && CABIN_NAMES[c.cabin]) names.push(CABIN_NAMES[c.cabin]);
  return names.map((n) => <Chip key={n} icon="star">{n}</Chip>);
}

export function ComfortChoice({ value, onChange }: { value: ComfortPick; onChange: (v: ComfortPick) => void }) {
  const [open, setOpen] = useState(value.flags.length > 0 || value.cabin !== "ANY");
  return (
    <View style={{ gap: 10 }} testID="comfort-box">
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} onPress={() => setOpen(!open)}>
        <Text style={{ color: C.info, fontWeight: "700", fontSize: 15 }}>{open ? "▾" : "▸"} Comfort: quiet, temperature, luggage, pets</Text>
      </Pressable>
      {open ? (
        <View style={{ gap: 10 }}>
          <MultiChoices label="Comfort" values={value.flags} options={FLAGS} max={FLAGS.length} onChange={(flags) => onChange({ ...value, flags })} />
          <Segmented label="Cabin temperature" value={value.cabin} onChange={(cabin) => onChange({ ...value, cabin })}
            options={[["ANY", "No preference"], ["COOL", "Cool"], ["WARM", "Warm"]]} />
          <Muted small>Your driver sees these. They don't change the price.</Muted>
        </View>
      ) : null}
    </View>
  );
}
