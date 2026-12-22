import { useCallback, useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { api, type NetworkNotice } from "./api";

/** What the desktop shell reports about a newer version (M1-23). */
export interface UpdateInfo {
  version: string;
  currentVersion: string;
  notes: string | null;
  downloadUrl: string;
}

/**
 * The desktop shell's updater. Release builds carry an update feed; in a
 * browser or a development build there is none, and nothing is checked.
 */
export const shell = {
  feed: async (): Promise<string | null> =>
    isTauri() ? ((await invoke<string | null>("update_feed")) ?? null) : null,
  check: () => invoke<UpdateInfo | null>("update_check"),
  install: () => invoke<void>("update_install"),
};

export type UpdateState =
  | { kind: "idle" }
  | { kind: "unavailable" }
  | { kind: "checking" }
  | { kind: "offline" }
  | { kind: "notice"; notice: NetworkNotice }
  | { kind: "current" }
  | { kind: "available"; info: UpdateInfo }
  | { kind: "installing"; info: UpdateInfo }
  | { kind: "error"; message: string };

export interface Updater {
  state: UpdateState;
  /** Hidden from the corner of the window until the next launch, or a check from Settings. */
  dismissed: boolean;
  check: (fromSettings?: boolean) => Promise<void>;
  allow: () => Promise<void>;
  dismiss: () => void;
  install: () => Promise<void>;
}

const DAY_MS = 24 * 60 * 60 * 1000;

const message = (err: unknown) => (err instanceof Error ? err.message : String(err));

/**
 * Checks once at start, again when offline mode is turned off, and daily
 * after that. Every check asks the engine's network gate first, so nothing
 * is fetched while offline mode is on or before the person allows it.
 */
export function useUpdater(offline: boolean, ready: boolean): Updater {
  const [state, setState] = useState<UpdateState>({ kind: "idle" });
  const [dismissed, setDismissed] = useState(false);
  const busy = useRef(false);

  const check = useCallback(async (fromSettings = false) => {
    if (busy.current) return;
    busy.current = true;
    if (fromSettings) setDismissed(false);
    try {
      const feed = await shell.feed();
      if (!feed) {
        setState({ kind: "unavailable" });
        return;
      }
      setState({ kind: "checking" });
      const gate = await api.updatePermission(feed);
      if (!gate.allowed) {
        if (gate.reason === "offline_mode") setState({ kind: "offline" });
        else if (gate.reason === "notice_needed") setState({ kind: "notice", notice: gate.notice });
        else setState({ kind: "unavailable" });
        return;
      }
      const info = await shell.check();
      setState(info ? { kind: "available", info } : { kind: "current" });
    } catch (err) {
      setState({ kind: "error", message: message(err) });
    } finally {
      busy.current = false;
    }
  }, []);

  useEffect(() => {
    if (!ready || offline) return;
    void check();
    const timer = window.setInterval(() => void check(), DAY_MS);
    return () => window.clearInterval(timer);
  }, [ready, offline, check]);

  const allow = useCallback(async () => {
    await api.allowNetwork("update_check");
    await check(true);
  }, [check]);

  const install = useCallback(async () => {
    if (state.kind !== "available") return;
    const { info } = state;
    try {
      const gate = await api.updatePermission(info.downloadUrl);
      if (!gate.allowed) {
        setState({
          kind: "error",
          message:
            gate.reason === "offline_mode"
              ? "Offline mode is on, so Burrow can't download the update."
              : "The update isn't on Burrow's update server, so Burrow didn't download it.",
        });
        return;
      }
      setState({ kind: "installing", info });
      await shell.install(); // Burrow restarts when this succeeds.
    } catch (err) {
      setState({ kind: "error", message: message(err) });
    }
  }, [state]);

  return { state, dismissed, check, allow, dismiss: () => setDismissed(true), install };
}
