import {useShell} from "../hub/shellCopy";
import {useAppStore} from "../state/store";
import {useFiles} from "./store";

/** Below this share of the model's memory there is nothing the person needs to know. */
const NEARLY_FULL = 0.8;

/** Says something only when a conversation is close to the most its model can keep in mind. */
export function ContextStatus({sessionId}: {sessionId: number}) {
  const t = useShell();
  const events = useAppStore((state) => state.eventsBySession[sessionId]);
  const caps = useFiles((state) => state.capabilities[sessionId]);
  const usage = [...(events ?? [])].reverse().find((stored) => stored.event.type === "usage")?.event;
  const used = usage?.type === "usage" ? usage.input_tokens : 0;
  if (!caps || caps.estimated || !Number.isFinite(caps.context_tokens) || used < caps.context_tokens * NEARLY_FULL) return null;
  return (
    <p className="context-status" role="status">
      <meter min={0} max={caps.context_tokens} value={Math.min(used, caps.context_tokens)} />{t.contextFull}
    </p>
  );
}
