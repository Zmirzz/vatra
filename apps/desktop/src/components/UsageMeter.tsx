import { levelOf, tightest, useLimits } from "../hub/limits";
import { spanUntil, useUsageCopy } from "../hub/usageCopy";
import { useAppStore } from "../state/store";
import { ProviderIcon } from "./ProviderIcon";

/** The limit that will stop the person first, for each account, always in view at the foot of the list. */
export function UsageMeter() {
  const t = useUsageCopy();
  const providers = useLimits((state) => state.providers);
  const rows = providers.flatMap((provider) => { const window = tightest(provider.windows); return window ? [{ provider, window }] : []; });
  if (!rows.length) return null;
  return (
    <button type="button" className="usage-meter" aria-label={`${t.title}: ${rows.map(({ provider, window }) => `${provider.name} ${Math.round(window.left * 100)}% ${t.left}`).join(", ")}`} onClick={() => useAppStore.setState({ settingsPage: "limits" })}>
      {rows.map(({ provider, window }) => {
        const percent = Math.round(window.left * 100);
        const reset = window.resets_at ? t.resets(spanUntil(window.resets_at, t)) : undefined;
        return (
          <span key={provider.id} className="usage-line" title={reset} data-level={levelOf(window.left)}>
            <ProviderIcon provider={provider.id === "codex" ? "openai" : provider.id} size={16} />
            <span className="usage-track" aria-hidden="true"><i style={{ width: `${percent}%` }} /></span>
            <b>{percent}%</b>
            <small>{t.short[window.key] ?? t.short.seven_day}</small>
          </span>
        );
      })}
    </button>
  );
}
