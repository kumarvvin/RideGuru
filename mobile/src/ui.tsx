// SPDX-License-Identifier: AGPL-3.0-only
// Small shared building blocks. Colours follow web/app.html.
import React, { useState } from "react";
import { ActivityIndicator, Modal, Pressable, ScrollView, StyleSheet, Text as RNText, TextInput, View, type TextInputProps, type TextProps, type ViewStyle } from "react-native";
import { tr } from "./i18n";

/** Text in the chosen language. Strings (and runs of strings and numbers) are translated. */
export function Text({ children, accessibilityLabel, ...props }: TextProps & { children?: React.ReactNode }) {
  const parts = React.Children.toArray(children);
  const plain = parts.every((c) => typeof c === "string" || typeof c === "number");
  const shown = plain && parts.length ? tr(parts.join("")) : parts.map((c) => (typeof c === "string" ? tr(c) : c));
  return <RNText accessibilityLabel={accessibilityLabel === undefined ? undefined : tr(accessibilityLabel)} {...props}>{shown}</RNText>;
}

export const C = {
  ink: "#131e38", ink2: "#26345a", muted: "#55607a", line: "#dce2ef", soft: "#eef1f7", bg: "#f5f7fb",
  accent: "#ffca48", infoBg: "#e8f0ff", info: "#163a8a", okBg: "#e6f4ec", ok: "#1a6b43",
  warnBg: "#fff6dc", warn: "#5c4a12", danger: "#a12d2d", white: "#ffffff",
};

export function H1({ children }: { children: React.ReactNode }) {
  return <Text accessibilityRole="header" style={s.h1}>{children}</Text>;
}

export function H2({ children }: { children: React.ReactNode }) {
  return <Text accessibilityRole="header" style={s.h2}>{children}</Text>;
}

export function Muted({ children, small }: { children: React.ReactNode; small?: boolean }) {
  return <Text style={[s.muted, small && { fontSize: 13 }]}>{children}</Text>;
}

export function Card({ children, style, highlight }: { children: React.ReactNode; style?: ViewStyle; highlight?: boolean }) {
  return <View style={[s.card, highlight && { borderColor: C.ink, borderWidth: 2 }, style]}>{children}</View>;
}

export function Row({ children, style }: { children: React.ReactNode; style?: ViewStyle }) {
  return <View style={[s.row, style]}>{children}</View>;
}

export function Banner({ kind = "info", children }: { kind?: "info" | "ok" | "warn"; children: React.ReactNode }) {
  const bg = kind === "ok" ? C.okBg : kind === "warn" ? C.warnBg : C.infoBg;
  const fg = kind === "ok" ? C.ok : kind === "warn" ? C.warn : C.info;
  return <View style={[s.banner, { backgroundColor: bg }]}><Text style={{ color: fg, fontSize: 15 }}>{children}</Text></View>;
}

export function Chip({ children, warn }: { children: React.ReactNode; warn?: boolean }) {
  return <View style={[s.chip, warn && { backgroundColor: C.warnBg }]}><Text style={[s.chipText, warn && { color: C.warn }]}>{children}</Text></View>;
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
  const bg = kind === "primary" ? C.ink : kind === "accent" ? C.accent : kind === "danger" ? C.white : C.white;
  const fg = kind === "primary" ? C.white : kind === "danger" ? C.danger : C.ink;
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
        kind !== "primary" && kind !== "accent" && { borderWidth: 1, borderColor: kind === "danger" ? C.danger : C.line }]}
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
          <Text style={[s.segmentText, v === value && { color: C.ink, fontWeight: "700" }]}>{text}</Text>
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
      <Pressable accessibilityLabel={tr("Close")} onPress={onClose} style={{ flex: 1, backgroundColor: "rgba(19,30,56,0.45)" }} />
      <View accessibilityViewIsModal style={{ backgroundColor: C.bg, borderTopLeftRadius: 20, borderTopRightRadius: 20, maxHeight: "85%" }}>
        <View style={{ flexDirection: "row", alignItems: "center", padding: 16, borderBottomWidth: 1, borderBottomColor: C.line }}>
          <Text accessibilityRole="header" style={[s.h2, { flex: 1 }]}>{title}</Text>
          <Pressable accessibilityRole="button" accessibilityLabel={tr("Close") + " " + tr(title)} onPress={onClose} style={{ minHeight: 44, justifyContent: "center", paddingHorizontal: 8 }}>
            <Text style={{ color: C.info, fontWeight: "700", fontSize: 16 }}>Close</Text>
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
  card: { backgroundColor: C.white, borderRadius: 16, borderWidth: 1, borderColor: C.line, padding: 16, gap: 12 },
  row: { flexDirection: "row", alignItems: "center", gap: 10, flexWrap: "wrap" },
  banner: { borderRadius: 12, padding: 12 },
  chip: { backgroundColor: C.soft, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4, alignSelf: "flex-start" },
  chipText: { color: C.ink2, fontSize: 13, fontWeight: "600" },
  button: { minHeight: 48, borderRadius: 12, paddingHorizontal: 16, alignItems: "center", justifyContent: "center" },
  buttonText: { fontSize: 16, fontWeight: "700" },
  segment: { flexDirection: "row", backgroundColor: C.soft, borderRadius: 12, padding: 4 },
  segmentItem: { flex: 1, minHeight: 40, alignItems: "center", justifyContent: "center", borderRadius: 9 },
  segmentOn: { backgroundColor: C.white, shadowColor: "#000", shadowOpacity: 0.08, shadowRadius: 4, shadowOffset: { width: 0, height: 1 } },
  segmentText: { color: C.muted, fontSize: 15 },
  choices: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  choice: { minHeight: 40, paddingHorizontal: 12, borderRadius: 10, borderWidth: 1, borderColor: C.line, backgroundColor: C.white, justifyContent: "center" },
  choiceOn: { backgroundColor: C.ink, borderColor: C.ink },
  choiceText: { color: C.ink, fontSize: 14, fontWeight: "600" },
  stepper: { flexDirection: "row", alignItems: "center", backgroundColor: C.soft, borderRadius: 12, padding: 4, flex: 1 },
  stepButton: { width: 44, height: 44, borderRadius: 10, backgroundColor: C.white, alignItems: "center", justifyContent: "center" },
  stepSign: { fontSize: 22, color: C.ink2 },
  stepValue: { flex: 1, textAlign: "center", fontWeight: "700", color: C.ink, fontSize: 15 },
  label: { color: C.muted, fontSize: 13, fontWeight: "600" },
  input: { minHeight: 48, borderWidth: 1, borderColor: C.line, borderRadius: 12, paddingHorizontal: 12, fontSize: 16, color: C.ink, backgroundColor: "#f8faff" },
  empty: { padding: 24, borderRadius: 16, borderWidth: 1, borderStyle: "dashed", borderColor: C.line },
});
