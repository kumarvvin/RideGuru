// SPDX-License-Identifier: AGPL-3.0-only
// Small shared building blocks. Colours follow web/app.html (the night look).
import React, { useState } from "react";
import { ActivityIndicator, Modal, Platform, Pressable, ScrollView, StyleSheet, Text as RNText, TextInput, View, type TextInputProps, type TextProps, type ViewStyle } from "react-native";
import { tr } from "./i18n";
import { Icon } from "./icons";

/** Text in the chosen language. Strings (and runs of strings and numbers) are translated. */
export function Text({ children, accessibilityLabel, ...props }: TextProps & { children?: React.ReactNode }) {
  const parts = React.Children.toArray(children);
  const plain = parts.every((c) => typeof c === "string" || typeof c === "number");
  const shown = plain && parts.length ? tr(parts.join("")) : parts.map((c) => (typeof c === "string" ? tr(c) : c));
  return <RNText accessibilityLabel={accessibilityLabel === undefined ? undefined : tr(accessibilityLabel)} {...props}>{shown}</RNText>;
}

// Night look: ink is the light text colour; surfaces are dark. `white` is for text on a raised or coloured fill.
export const C = {
  ink: "#e8edf6", ink2: "#c7d2e3", muted: "#9aa7bd", line: "#26324b", soft: "#1a2336", bg: "#07090f",
  surface: "#111522", surface2: "#181e2e", raised: "#1e2a44", field: "#0f1422", edge: "#4f5d86",
  glowA: "#38bdf8", glowB: "#818cf8", emerald: "#10b981", emeraldText: "#34d399",
  accent: "#f5a623", infoBg: "#0c1d28", info: "#bae6fd", okBg: "#0d2018", ok: "#86efac",
  warnBg: "#221c0c", warn: "#fde68a", danger: "#fda4af", dangerBg: "#3a121b", white: "#ffffff",
};

export function H1({ children }: { children: React.ReactNode }) {
  return <Text accessibilityRole="header" style={s.h1}>{children}</Text>;
}

export function H2({ children }: { children: React.ReactNode }) {
  return <Text accessibilityRole="header" style={s.h2}>{children}</Text>;
}

export function Muted({ children, small, testID }: { children: React.ReactNode; small?: boolean; testID?: string }) {
  return <Text testID={testID} style={[s.muted, small && { fontSize: 13 }]}>{children}</Text>;
}

export function Card({ children, style, highlight }: { children: React.ReactNode; style?: ViewStyle; highlight?: boolean }) {
  return <View style={[s.card, highlight && { borderColor: C.glowB, borderWidth: 1.5, backgroundColor: C.raised, shadowColor: C.glowB, shadowOpacity: 0.35, shadowRadius: 12, shadowOffset: { width: 0, height: 0 } }, style]}>{children}</View>;
}

export function Row({ children, style }: { children: React.ReactNode; style?: ViewStyle }) {
  return <View style={[s.row, style]}>{children}</View>;
}

export function Banner({ kind = "info", children }: { kind?: "info" | "ok" | "warn"; children: React.ReactNode }) {
  const bg = kind === "ok" ? C.okBg : kind === "warn" ? C.warnBg : C.infoBg;
  const fg = kind === "ok" ? C.ok : kind === "warn" ? C.warn : C.info;
  const edge = kind === "ok" ? "#1f4d33" : kind === "warn" ? "#5b4a1d" : "#1d4050";
  return <View style={[s.banner, { backgroundColor: bg, borderColor: edge }]}><Text style={{ color: fg, fontSize: 15 }}>{children}</Text></View>;
}

export function Chip({ children, warn, ok, icon }: { children: React.ReactNode; warn?: boolean; ok?: boolean; icon?: string }) {
  const fg = warn ? C.warn : ok ? C.ok : C.ink2;
  return (
    <View style={[s.chip, { flexDirection: "row", alignItems: "center", gap: 5 }, warn && { backgroundColor: C.warnBg, borderColor: "#5b4a1d" },
      ok && { backgroundColor: C.okBg, borderColor: "#1f4d33" }]}>
      {icon ? <Icon name={icon} size={14} color={fg} /> : null}
      <Text style={[s.chipText, { color: fg, fontVariant: ["tabular-nums"] }]}>{children}</Text>
    </View>
  );
}

/** The booking button bar: stays at the bottom of the screen while the rider scrolls the choices (web build);
 *  in place on native, where scroll views have no sticky footers. */
export function StickyBar({ children, trip }: { children: React.ReactNode; trip?: string | null }) {
  const sticky = Platform.OS === "web" ? ({ position: "sticky", bottom: 0, zIndex: 5 } as unknown as ViewStyle) : null;
  return (
    <View testID="sticky-bar" style={[{ gap: 6, marginHorizontal: -16, paddingHorizontal: 16, paddingTop: 10, paddingBottom: 12,
      backgroundColor: "rgba(7,9,15,0.86)", borderTopWidth: 1, borderColor: "rgba(255,255,255,0.08)" }, sticky,
      Platform.OS === "web" ? ({ backdropFilter: "blur(14px)" } as unknown as ViewStyle) : null]}>
      {trip ? <Text style={{ color: C.muted, fontSize: 13, fontVariant: ["tabular-nums"] }}>{trip}</Text> : null}
      {children}
    </View>
  );
}

type ButtonProps = {
  label: string;
  onPress: () => void | Promise<void>;
  kind?: "primary" | "ghost" | "danger" | "accent";
  disabled?: boolean;
  testID?: string;
};

/** Disables itself while its action runs; errors go to onError via run(). */
export function Button({ label, onPress, kind = "primary", disabled, testID }: ButtonProps) {
  const [busy, setBusy] = useState(false);
  const off = disabled || busy;
  // Primary is the glowing outline of the night look; accent is RideGuru yellow.
  const bg = kind === "primary" ? "#162036" : kind === "accent" ? C.accent : C.surface2;
  const fg = kind === "primary" ? C.white : kind === "accent" ? "#111827" : kind === "danger" ? C.danger : C.ink;
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={tr(label)}
      accessibilityState={{ disabled: off, busy }}
      disabled={off}
      onPress={async () => {
        setBusy(true);
        try {
          await onPress();
        } finally {
          setBusy(false);
        }
      }}
      style={({ pressed }) => [s.button, { backgroundColor: bg, opacity: off ? 0.5 : pressed ? 0.85 : 1 },
        kind === "primary" && s.glow,
        kind !== "primary" && kind !== "accent" && { borderWidth: 1, borderColor: kind === "danger" ? "#7f1d33" : C.line }]}
    >
      {busy ? <ActivityIndicator color={fg} /> : <Text style={[s.buttonText, { color: fg }]}>{label}</Text>}
    </Pressable>
  );
}

/** Two to four mutually exclusive choices. */
export function Segmented<T extends string>({ value, options, onChange, label }:
  { value: T; options: [T, string][]; onChange: (v: T) => void; label: string }) {
  return (
    <View accessibilityRole="radiogroup" accessibilityLabel={tr(label)} style={s.segment}>
      {options.map(([v, text]) => (
        <Pressable key={v} accessibilityRole="radio" accessibilityState={{ selected: v === value }} accessibilityLabel={tr(text)}
          onPress={() => onChange(v)} style={[s.segmentItem, v === value && s.segmentOn]}>
          <Text style={[s.segmentText, v === value && { color: C.white, fontWeight: "700" }]}>{text}</Text>
        </Pressable>
      ))}
    </View>
  );
}

/** Wrapping list of selectable chips (areas, pickup points, times). */
export function Choices<T extends string>({ value, options, onChange, label }:
  { value: T; options: [T, string][]; onChange: (v: T) => void; label: string }) {
  return (
    <View accessibilityRole="radiogroup" accessibilityLabel={tr(label)} style={s.choices}>
      {options.map(([v, text]) => (
        <Pressable key={v} accessibilityRole="radio" accessibilityState={{ selected: v === value }} accessibilityLabel={tr(label) + ": " + tr(text)}
          onPress={() => onChange(v)} style={[s.choice, v === value && s.choiceOn]}>
          <Text style={[s.choiceText, v === value && { color: C.white }]}>{text}</Text>
        </Pressable>
      ))}
    </View>
  );
}

export function Stepper({ label, value, min, max, onChange, unit, format }:
  { label: string; value: number; min: number; max: number; onChange: (n: number) => void; unit: [string, string]; format?: (n: number) => string }) {
  const shown = format ? format(value) : `${value} ${value === 1 ? unit[0] : unit[1]}`;
  return (
    <View style={s.stepper}>
      <Pressable accessibilityRole="button" accessibilityLabel={tr("Fewer " + unit[1])} disabled={value <= min}
        onPress={() => onChange(value - 1)} style={[s.stepButton, value <= min && { opacity: 0.4 }]}><Text style={s.stepSign}>−</Text></Pressable>
      <Text accessibilityLabel={tr(label) + ": " + tr(shown)} style={s.stepValue}>{shown}</Text>
      <Pressable accessibilityRole="button" accessibilityLabel={tr("More " + unit[1])} disabled={value >= max}
        onPress={() => onChange(value + 1)} style={[s.stepButton, value >= max && { opacity: 0.4 }]}><Text style={s.stepSign}>+</Text></Pressable>
    </View>
  );
}

export function Field({ label, ...props }: TextInputProps & { label: string }) {
  return (
    <View style={{ gap: 4 }}>
      <Text style={s.label}>{label}</Text>
      <TextInput accessibilityLabel={tr(label)} placeholderTextColor={C.muted} style={s.input} {...props} />
    </View>
  );
}

export function Label({ children }: { children: React.ReactNode }) {
  return <Text style={s.label}>{children}</Text>;
}

/** A bottom sheet for short tasks (help, rating). Closes on the backdrop or "Close". */
export function Sheet({ title, visible, onClose, children }: { title: string; visible: boolean; onClose: () => void; children: React.ReactNode }) {
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable accessibilityLabel={tr("Close")} onPress={onClose} style={{ flex: 1, backgroundColor: "rgba(3,6,12,0.7)" }} />
      <View accessibilityViewIsModal style={{ backgroundColor: C.surface2, borderTopLeftRadius: 24, borderTopRightRadius: 24, borderTopWidth: 1, borderColor: "#253149", maxHeight: "85%" }}>
        <View style={{ flexDirection: "row", alignItems: "center", padding: 16, borderBottomWidth: 1, borderBottomColor: C.line }}>
          <Text accessibilityRole="header" style={[s.h2, { flex: 1 }]}>{title}</Text>
          <Pressable accessibilityRole="button" accessibilityLabel={tr("Close") + " " + tr(title)} onPress={onClose} style={{ minHeight: 44, justifyContent: "center", paddingHorizontal: 8 }}>
            <Text style={{ color: "#a5b4fc", fontWeight: "700", fontSize: 16 }}>Close</Text>
          </Pressable>
        </View>
        <ScrollView contentContainerStyle={{ padding: 16, gap: 12, paddingBottom: 32 }} keyboardShouldPersistTaps="handled">{children}</ScrollView>
      </View>
    </Modal>
  );
}

/** Pick any number up to `max` (tags). */
export function MultiChoices({ values, options, onChange, label, max }:
  { values: string[]; options: [string, string][]; onChange: (v: string[]) => void; label: string; max: number }) {
  return (
    <View accessibilityLabel={tr(label)} style={s.choices}>
      {options.map(([v, text]) => {
        const on = values.includes(v);
        return (
          <Pressable key={v} accessibilityRole="checkbox" accessibilityState={{ checked: on }} accessibilityLabel={tr(label) + ": " + tr(text)}
            onPress={() => onChange(on ? values.filter((x) => x !== v) : values.length < max ? [...values, v] : values)}
            style={[s.choice, on && s.choiceOn]}>
            <Text style={[s.choiceText, on && { color: C.white }]}>{text}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <View style={s.empty}><Text style={{ color: C.muted, textAlign: "center", fontSize: 15 }}>{children}</Text></View>;
}

export const s = StyleSheet.create({
  h1: { fontSize: 26, fontWeight: "800", color: C.ink, letterSpacing: -0.5 },
  h2: { fontSize: 19, fontWeight: "700", color: C.ink },
  muted: { color: C.muted, fontSize: 15 },
  card: { backgroundColor: C.surface, borderRadius: 20, borderWidth: 1, borderColor: "rgba(255,255,255,0.07)", borderTopColor: "rgba(255,255,255,0.11)", padding: 16, gap: 12 },
  row: { flexDirection: "row", alignItems: "center", gap: 10, flexWrap: "wrap" },
  banner: { borderRadius: 14, padding: 12, borderWidth: 1 },
  chip: { backgroundColor: C.surface2, borderWidth: 1, borderColor: "#2a3650", borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4, alignSelf: "flex-start" },
  chipText: { color: C.ink2, fontSize: 13, fontWeight: "600" },
  button: { minHeight: 50, borderRadius: 16, paddingHorizontal: 16, alignItems: "center", justifyContent: "center" },
  buttonText: { fontSize: 16, fontWeight: "700" },
  glow: { borderWidth: 1.5, borderColor: C.glowB, shadowColor: "#818cf8", shadowOpacity: 0.45, shadowRadius: 14, shadowOffset: { width: 0, height: 0 } },
  segment: { flexDirection: "row", backgroundColor: "#0b1120", borderWidth: 1, borderColor: "#222d44", borderRadius: 14, padding: 4 },
  segmentItem: { flex: 1, flexBasis: 0, minHeight: 40, paddingHorizontal: 4, alignItems: "center", justifyContent: "center", borderRadius: 10 },
  segmentOn: { backgroundColor: C.raised, borderWidth: 1, borderColor: C.edge },
  segmentText: { color: C.muted, fontSize: 14, textAlign: "center" },
  choices: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  choice: { minHeight: 40, paddingHorizontal: 12, borderRadius: 10, borderWidth: 1, borderColor: "#2a3650", backgroundColor: C.surface2, justifyContent: "center" },
  choiceOn: { backgroundColor: "#1d2342", borderColor: "#6d74d8" },
  choiceText: { color: C.ink, fontSize: 14, fontWeight: "600" },
  stepper: { flexDirection: "row", alignItems: "center", backgroundColor: C.field, borderWidth: 1, borderColor: "#2a3650", borderRadius: 12, padding: 4, flex: 1 },
  stepButton: { width: 44, height: 44, borderRadius: 10, backgroundColor: C.surface, borderWidth: 1, borderColor: "#2a3650", alignItems: "center", justifyContent: "center" },
  stepSign: { fontSize: 22, color: C.ink2 },
  stepValue: { flex: 1, textAlign: "center", fontWeight: "700", color: C.ink, fontSize: 15 },
  label: { color: C.muted, fontSize: 13, fontWeight: "600" },
  input: { minHeight: 48, borderWidth: 1, borderColor: "#2a3650", borderRadius: 14, paddingHorizontal: 12, fontSize: 16, color: C.ink, backgroundColor: C.field },
  empty: { padding: 24, borderRadius: 16, borderWidth: 1, borderStyle: "dashed", borderColor: "#33405a" },
});
