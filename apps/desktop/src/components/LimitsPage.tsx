import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { levelOf, refreshAllLimits, refreshLimits, useLimits, type LimitWindow, type ProviderLimits } from "../hub/limits";
import { compact, spanUntil, useUsageCopy, type UsageCopy } from "../hub/usageCopy";
import { useClient } from "../rpc/context";
import { useAppStore } from "../state/store";
import { ProviderIcon } from "./ProviderIcon";

type History = { length: number; providers: { id: string; name: string; allowed: boolean; days: Record<string, number> | null }[] };

const nameOf = (key: string, t: UsageCopy) => (key.startsWith("model:") ? t.model(key.slice(6)) : t.names[key] ?? key.replace(/_/g, " "));
const resetOf = (window: LimitWindow, t: UsageCopy) => (window.resets_at ? spanUntil(window.resets_at, t) : window.resets_text ?? "");
const pad = (n: number) => String(n).padStart(2, "0");
const dayKey = (date: Date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;

function Limit({ window, t }: { window: LimitWindow; t: UsageCopy }) {
  const percent = Math.round(window.left * 100);
  const reset = resetOf(window, t);
  return (
    <div className="limit-row">
      <div className="limit-name">
        <b>{nameOf(window.key, t)}</b>
        <span className="limit-percent"><strong>{percent}%</strong> {t.left}</span>
      </div>
      <div className="limit-bar" role="progressbar" aria-label={nameOf(window.key, t)} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} data-level={levelOf(window.left)}>
        <span style={{ width: `${percent}%` }} />
      </div>
      {reset ? <span className="limit-reset">{percent === 0 ? t.out(reset) : t.resets(reset)}</span> : null}
    </div>
  );
}

function ProviderCard({ provider, t }: { provider: ProviderLimits; t: UsageCopy }) {
  const client = useClient();
  const busy = useLimits((state) => state.busy.includes(provider.id));
  const failed = useLimits((state) => state.failed[provider.id]);
  const minutes = provider.updated ? Math.max(0, Math.floor((Date.now() / 1000 - provider.updated) / 60)) : null;
  return (
    <article className="limits-card" aria-label={provider.name}>
      <header>
        <h3><ProviderIcon provider={provider.id === "codex" ? "openai" : provider.id} size={22} />{provider.name}{provider.plan ? <small>{provider.plan[0].toUpperCase() + provider.plan.slice(1)}</small> : null}</h3>
        <button type="button" className="icon" disabled={busy} aria-label={`${t.refresh}: ${provider.name}`} title={t.refresh} onClick={() => void refreshLimits(client, provider.id)}><RefreshCw size={17} aria-hidden="true" data-busy={busy} /></button>
      </header>
      {provider.windows.map((window) => <Limit key={window.key} window={window} t={t} />)}
      {!provider.windows.length && !failed ? <p role="status" className="help">{t.reading}</p> : null}
      {failed ? <div role="alert" className="limits-failed"><p>{t.failed} {provider.windows.length ? t.stale : ""}</p><small>{failed}</small></div> : null}
      {minutes !== null ? <small className="limits-updated">{busy ? t.refreshing : t.updated(minutes < 1 ? t.justNow : minutes < 90 ? t.minutesAgo(minutes) : new Date(provider.updated! * 1000).toLocaleString(t.lang === "ro" ? "ro-RO" : "en-GB", { dateStyle: "medium", timeStyle: "short" }))}</small> : null}
    </article>
  );
}

/** Thirty days as bars. The day under the pointer, or reached with the arrow keys, is written out above them. */
function DayChart({ name, days, length, t }: { name: string; days: Record<string, number>; length: number; t: UsageCopy }) {
  const [picked, setPicked] = useState<number | null>(null);
  const bars = useMemo(() => {
    const now = new Date();
    return Array.from({ length }, (_, index) => { const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (length - 1 - index)); return { date, tokens: days[dayKey(date)] ?? 0 }; });
  }, [days, length]);
  const most = Math.max(...bars.map((bar) => bar.tokens));
  const total = bars.reduce((sum, bar) => sum + bar.tokens, 0);
  if (total === 0) return <p className="help">{t.noHistory}</p>;
  const active = bars.filter((bar) => bar.tokens > 0).length;
  const locale = t.lang === "ro" ? "ro-RO" : "en-GB";
  const long = (date: Date) => date.toLocaleDateString(locale, { weekday: "long", day: "numeric", month: "long" });
  const short = (date: Date) => date.toLocaleDateString(locale, { day: "numeric", month: "short" });
  const shown = bars[picked ?? length - 1];
  const move = (by: number) => setPicked((old) => Math.min(length - 1, Math.max(0, (old ?? length - 1) + by)));
  return (
    <div className="day-chart">
      <dl>
        <div><dt>{t.total}</dt><dd>{compact(total, t.lang)}</dd></div>
        <div><dt>{t.average}</dt><dd>{compact(total / active, t.lang)}</dd></div>
        <div><dt>{t.busiest}</dt><dd>{compact(most, t.lang)}</dd></div>
      </dl>
      <p className="day-shown" aria-live="polite"><b>{compact(shown.tokens, t.lang)} {t.tokens}</b> {picked === null || picked === length - 1 ? t.today.toLowerCase() : long(shown.date)}</p>
      <div className="day-bars" role="img" tabIndex={0} aria-label={`${t.chart(name)}. ${t.total}: ${compact(total, t.lang)}`} onPointerLeave={() => setPicked(null)} onBlur={() => setPicked(null)}
        onKeyDown={(event) => { if (event.key === "ArrowLeft") { event.preventDefault(); move(-1); } if (event.key === "ArrowRight") { event.preventDefault(); move(1); } }}>
        {bars.map((bar, index) => (
          <span key={index} data-picked={picked === index} onPointerEnter={() => setPicked(index)}><i style={{ height: bar.tokens ? `max(3px, ${(bar.tokens / most) * 100}%)` : 0 }} /></span>
        ))}
      </div>
      <div className="day-axis" aria-hidden="true"><span>{short(bars[0].date)}</span><span>{short(bars[Math.floor(length / 2)].date)}</span><span>{t.today}</span></div>
    </div>
  );
}

/** What is left of each subscription at this moment, and what was used on each of the last thirty days. */
export function LimitsPage() {
  const client = useClient();
  const t = useUsageCopy();
  const { providers, loaded } = useLimits();
  const updated = providers.map((provider) => provider.updated).join("|");
  const [history, setHistory] = useState<History | null>(null);
  const [counting, setCounting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [, tick] = useState(0);

  const loadHistory = useCallback(async () => {
    const found = await client.call<History>("limits.history", { tz_offset_min: -new Date().getTimezoneOffset() });
    if (Array.isArray(found?.providers)) setHistory(found);
  }, [client]);
  useEffect(() => {
    void refreshAllLimits(client);
    // "Starts over in" and "updated" move on by themselves.
    const timer = setInterval(() => tick((count) => count + 1), 30_000);
    return () => clearInterval(timer);
  }, [client]);
  useEffect(() => { loadHistory().catch(() => undefined); }, [loadHistory, updated]);

  const allow = async (allowed: boolean) => {
    setCounting(allowed); setError(null);
    try { await client.call("limits.allow_history", { allowed }); await loadHistory(); }
    catch (caught) { setError((caught as Error).message); }
    finally { setCounting(false); }
  };

  if (loaded && providers.length === 0) {
    return <section className="limits-page"><p>{t.nothing}</p><button type="button" className="primary" onClick={() => useAppStore.setState({ settingsPage: "agents" })}>{t.connect}</button></section>;
  }
  return (
    <section className="limits-page">
      <p className="help">{t.intro}</p>
      {!loaded ? <p role="status">{t.reading}</p> : null}
      <div className="limits-cards">{providers.map((provider) => <ProviderCard key={provider.id} provider={provider} t={t} />)}</div>
      {history?.providers.length ? <>
        <div className="usage-history-head"><h3>{t.history}</h3><p className="help">{t.whatTokens}</p></div>
        {history.providers.map((provider) => (
          <article key={provider.id} className="usage-history" aria-label={t.chart(provider.name)}>
            <h4><ProviderIcon provider={provider.id === "codex" ? "openai" : provider.id} size={18} />{provider.name}</h4>
            {!provider.allowed ? <div className="usage-allow">
              <b>{t.allowTitle}</b><p>{t.allowBody}</p>
              {counting ? <p role="status">{t.counting}</p> : <button type="button" className="primary" onClick={() => void allow(true)}>{t.allow}</button>}
            </div> : provider.days ? <>
              <DayChart name={provider.name} days={provider.days} length={history.length} t={t} />
              <small>{provider.id === "claude" ? t.claudeNote : t.codexNote} {provider.id === "claude" ? <button type="button" className="link" onClick={() => void allow(false)}>{t.disallow}</button> : null}</small>
            </> : <p role="status" className="help">{t.reading}</p>}
          </article>
        ))}
      </> : null}
      {error ? <p role="alert">{error}</p> : null}
    </section>
  );
}
