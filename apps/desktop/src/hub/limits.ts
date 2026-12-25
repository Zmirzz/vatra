import {useEffect} from "react";
import {create} from "zustand";
import {useClient} from "../rpc/context";
import type {RpcClient} from "../rpc/client";
import {useAppStore} from "../state/store";

export type LimitWindow = {key: string; left: number; resets_at?: number | null; resets_text?: string | null};
export type ProviderLimits = {id: string; name: string; refreshable: boolean; updated?: number | null; plan?: string | null; windows: LimitWindow[]};

/** While the app is open the numbers are read again this often, and a little after each answer. */
const EVERY_MS = 5 * 60_000;
const AFTER_ANSWER_MS = 3_000;

export const useLimits = create<{providers: ProviderLimits[]; loaded: boolean; busy: string[]; failed: Record<string, string>}>(() => ({providers: [], loaded: false, busy: [], failed: {}}));

type Reply = {providers?: ProviderLimits[]} | undefined;
const keep = (reply: Reply) => { if (Array.isArray(reply?.providers)) useLimits.setState({providers: reply.providers, loaded: true}); };

export async function refreshLimits(client: RpcClient, id: string): Promise<void> {
  if (useLimits.getState().busy.includes(id)) return;
  useLimits.setState((state) => ({busy: [...state.busy, id]}));
  try {
    keep(await client.call<Reply>("limits.refresh", {provider: id}));
    useLimits.setState((state) => ({failed: Object.fromEntries(Object.entries(state.failed).filter(([key]) => key !== id))}));
  } catch (caught) {
    const why = caught instanceof Error ? caught.message : String(caught);
    useLimits.setState((state) => ({failed: {...state.failed, [id]: why}}));
  } finally {
    useLimits.setState((state) => ({busy: state.busy.filter((other) => other !== id)}));
  }
}

export async function readLimits(client: RpcClient): Promise<void> {
  try { keep(await client.call<Reply>("limits.get", {})); } catch { /* the last numbers stay */ }
}
/** Shows what is stored at once, then asks each provider for the numbers of this moment. */
export async function refreshAllLimits(client: RpcClient): Promise<void> {
  await readLimits(client);
  await Promise.all(useLimits.getState().providers.filter((provider) => provider.refreshable).map((provider) => refreshLimits(client, provider.id)));
}

/** Keeps the numbers true while the app is open. Mounted once, by the app itself. */
export function useLimitsKeeper(): void {
  const client = useClient();
  const connected = useAppStore((state) => state.status === "connected");
  const agents = useAppStore((state) => state.agents.filter((name) => !name.startsWith("local:")).join("|"));
  useEffect(() => {
    if (!connected || !agents) return;
    void refreshAllLimits(client);
    const every = setInterval(() => { if (!document.hidden) void refreshAllLimits(client); }, EVERY_MS);
    let soon: ReturnType<typeof setTimeout> | undefined;
    const off = client.on((notice) => {
      if (notice.method !== "turn_state" || notice.params.running) return;
      clearTimeout(soon);
      soon = setTimeout(() => void refreshAllLimits(client), AFTER_ANSWER_MS);
    });
    return () => { clearInterval(every); clearTimeout(soon); off(); };
  }, [client, connected, agents]);
}

export const levelOf = (left: number): "ok" | "low" | "critical" => (left >= 0.3 ? "ok" : left >= 0.1 ? "low" : "critical");
/** The window that will stop the person first. */
export const tightest = (windows: LimitWindow[]): LimitWindow | null => windows.reduce<LimitWindow | null>((worst, window) => (!worst || window.left < worst.left ? window : worst), null);
