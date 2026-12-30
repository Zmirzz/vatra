import {useEffect} from "react";
import {create} from "zustand";
import type {RpcClient} from "../rpc/client";
import {useClient} from "../rpc/context";
import {useAppStore} from "../state/store";

export type VoicePhase = "off" | "installing" | "starting" | "on";
/** The choice that means: decided on this computer. */
export const LOCAL = "local";
export type VoiceStatus = {
  supported: boolean; installed: boolean; phase: VoicePhase;
  local: {possible: boolean; installed: boolean}; sizes: {local: number; online: number};
  choices: {agent: string; model: string; suggested?: string | null}[]; agent: string | null; model?: string | null;
};
export type VoiceProgress = {bytes: number; total: number; file: string};
export type VoiceMessage = {kind: "pressed" | "opened" | "shown" | "confirm" | "confirmSeen" | "confirmText" | "wrote" | "moved" | "nothingChanged" | "alreadySo" | "set"; name: string} | {kind: "problem"; text: string} | {kind: "typed" | "done" | "screenChanged" | "notHere" | "unsure" | "sayWhatToType" | "stopped" | "looking" | "gettingReady" | "writing" | "needWriter" | "textNotFound" | "noBoard"};
export type VoiceLive = {microphone: boolean; speaking: boolean; working: boolean; switching?: boolean; heard: string | null; message: VoiceMessage | null};

export const useVoice = create<{status: VoiceStatus | null; open: boolean; progress: VoiceProgress | null; error: string | null}>(() => ({status: null, open: false, progress: null, error: null}));

const keep = (status: VoiceStatus) => { if (typeof status?.supported === "boolean") useVoice.setState({status}); };

/** One request about voice control. Its reply is the new state; a failure is shown in the dialog. */
export async function askVoice(client: RpcClient, method: "install" | "cancel" | "start" | "stop" | "remove" | "status", params: Record<string, unknown> = {}): Promise<boolean> {
  useVoice.setState({error: null});
  try {
    keep(await client.call<VoiceStatus>(`voice.${method}`, params));
    return true;
  } catch (caught) {
    const why = (caught as Error).message;
    // Stopping a download was the person's own choice, not a fault to report.
    if (!/cancell?ed/i.test(why)) useVoice.setState({error: why, open: true});
    return false;
  }
}

/** The AI chosen last time, while it can still be used. */
export function chosenAgent(status: VoiceStatus): string | null {
  if (status.agent === LOCAL) return status.local.installed ? LOCAL : null;
  return status.choices.find((choice) => choice.agent === status.agent)?.agent ?? null;
}

/** The button: on or off when everything is chosen, and the dialog when something is still needed. */
export function toggleVoice(client: RpcClient): void {
  const {status} = useVoice.getState();
  if (!status) return;
  const agent = chosenAgent(status);
  if (status.phase === "on") void askVoice(client, "stop");
  else if (status.phase === "off" && status.installed && agent) void askVoice(client, "start", {agent, model: status.model ?? null});
  else useVoice.setState({open: true, error: null});
}

/** Follows the service, since voice control can also be turned off on its bar. Mounted once, by the app. */
export function useVoiceKeeper(): void {
  const client = useClient();
  const connected = useAppStore((state) => state.status === "connected");
  const agents = useAppStore((state) => state.agents.join("|"));
  const open = useVoice((state) => state.open);
  const on = useVoice((state) => state.status?.phase === "on");
  useEffect(() => {
    if (!connected) return;
    client.call<VoiceStatus>("voice.status", {}).then(keep).catch(() => undefined);
  }, [client, connected, agents, open]);
  useEffect(() => client.on((notice) => {
    if (notice.method === "voice_progress") useVoice.setState({progress: notice.params});
    if (notice.method === "voice_state") useVoice.setState((state) => ({progress: null, status: state.status && {...state.status, phase: notice.params.phase}}));
  }), [client]);
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    void import("@tauri-apps/api/core").then(({invoke}) => invoke("voice_bar", {open: on})).catch(() => undefined);
  }, [on]);
}
