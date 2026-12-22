// SPDX-License-Identifier: AGPL-3.0-only
// #94: block the driver of a past ride, and the list of blocked drivers with unblock.
import React from "react";
import { Alert, Platform } from "react-native";
import type { components } from "../api/schema";
import type { Ride } from "../api/client";
import { useApp, useLoad } from "../app-context";
import { niceName } from "../format";
import { Button, Card, H2, Muted, Row, Text } from "../ui";

type Block = components["schemas"]["DriverBlock"];

function confirm(message: string): Promise<boolean> {
  if (Platform.OS === "web") return Promise.resolve(window.confirm(message));
  return new Promise((resolve) => Alert.alert("Block driver", message, [
    { text: "Cancel", style: "cancel", onPress: () => resolve(false) },
    { text: "Block", style: "destructive", onPress: () => resolve(true) },
  ]));
}

export function BlockDriverButton({ r }: { r: Ride }) {
  const { api, toast, refresh } = useApp();
  if (!r.driver || (r.status !== "COMPLETED" && r.status !== "CANCELLED")) return null;
  const block = async () => {
    if (!(await confirm(`Block ${niceName(r.driver)}? You won't be matched with this driver again. They aren't told. You can unblock in Account.`))) return;
    try {
      await api.post("/requests/{id}/block-driver", {}, { id: r.id, action: "block:" + r.id });
      toast("Driver blocked. You won't be matched again.");
    } catch (e) { toast((e as Error).message, true); }
    refresh();
  };
  return <Button kind="ghost" testID={"block-" + r.id} label="Block driver" onPress={block} />;
}

export function BlockedCard() {
  const { api, toast } = useApp();
  const { data, reload } = useLoad(() => api.get<{ drivers: Block[] }>("/blocked-drivers"));
  const drivers = data?.drivers ?? [];
  if (!drivers.length) return null;
  return (
    <Card>
      <H2>Blocked drivers</H2>
      <Muted small>You won't be matched with these drivers. They aren't told.</Muted>
      {drivers.map((b) => (
        <Row key={b.id} style={{ justifyContent: "space-between" }}>
          <Text>{niceName(b.driver)}</Text>
          <Button kind="ghost" label="Unblock" onPress={async () => {
            try { await api.post("/blocked-drivers/{id}/unblock", {}, { id: b.id, action: "unblock:" + b.id }); toast("Driver unblocked."); }
            catch (e) { toast((e as Error).message, true); }
            reload();
          }} />
        </Row>
      ))}
    </Card>
  );
}
