import {useEffect} from "react";
import {create} from "zustand";
import type {RpcClient} from "../rpc/client";
import {useClient} from "../rpc/context";
import {useAppStore} from "../state/store";

export type VoicePhase = "off" | "installing" | "starting" | "on";
export type VoiceStatus = {supported: boolean; installed: boolean; phase: VoicePhase; choices: {agent: string; model: string; local: boolean; suggested?: string | null}[]; agent: string | null; model?: string | null};

export const useVoice = create<{status: VoiceStatus | null; open: boolean; line: string | null; error: string | null}>(() => ({status: null, open: false, line: null, error: null}));

const keep = (status: VoiceStatus) => { if (typeof status?.supported === "boolean") useVoice.setState({status}); };

/** One request about voice control. Its reply is the new state; a failure is shown in the dialog. */
export async function askVoice(client: RpcClient, method: "install" | "start" | "stop" | "remove" | "status", params: Record<string, unknown> = {}): Promise<boolean> {
  useVoice.setState({error: null});
  try {
    keep(await client.call<VoiceStatus>(`voice.${method}`, params));
    return true;
  } catch (caught) {
    useVoice.setState({error: (caught as Error).message, open: true});
    return false;
  }
}

/** The AI chosen last time, while it still exists. */
export const chosenAgent = (status: VoiceStatus) => status.choices.find((choice) => choice.agent === status.agent)?.agent ?? null;

/** The button: on or off when everything is chosen, and the dialog when something is still needed. */
export function toggleVoice(client: RpcClient): void {
  const {status} = useVoice.getState();
  if (!status) return;
  const agent = chosenAgent(status);
  if (status.phase === "on") void askVoice(client, "stop");
  else if (status.phase === "off" && status.installed && agent) void askVoice(client, "start", {agent, model: status.model ?? null});
  else useVoice.setState({open: true, error: null});
}

/** Follows the service, since the bar can also be closed on the bar itself. Mounted once, by the app. */
export function useVoiceKeeper(): void {
  const client = useClient();
  const connected = useAppStore((state) => state.status === "connected");
  const agents = useAppStore((state) => state.agents.join("|"));
  const open = useVoice((state) => state.open);
  useEffect(() => {
    if (!connected) return;
    client.call<VoiceStatus>("voice.status", {}).then(keep).catch(() => undefined);
  }, [client, connected, agents, open]);
  useEffect(() => client.on((notice) => {
    if (notice.method === "voice_progress") useVoice.setState({line: notice.params.line});
    if (notice.method === "voice_state") useVoice.setState((state) => ({line: null, status: state.status && {...state.status, phase: notice.params.phase}}));
  }), [client]);
}
