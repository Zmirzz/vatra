import type { RpcClient } from "../rpc/client";
import { openSession } from "../state/store";
import { navigateWorkspace, workspaceCache } from "./store";

/** Brings the conversation page forward. False when unsaved work keeps the person where they are. */
export async function showConversations(): Promise<boolean> {
  if (workspaceCache.selection.area === "conversations") return true;
  return navigateWorkspace({ ...workspaceCache.selection, area: "conversations", itemId: null });
}

/** Opens a conversation from anywhere in the app, not only from the conversation page. */
export function openConversation(client: RpcClient, sessionId: number): void {
  if (workspaceCache.selection.area === "conversations") {
    openSession(client, sessionId);
    return;
  }
  void showConversations().then((ok) => { if (ok) openSession(client, sessionId); });
}
