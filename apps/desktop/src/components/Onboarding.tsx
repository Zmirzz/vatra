import { Cpu, KeyRound, UserRound, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { agentLabel } from "../conversation/labels";
import { copy } from "../copy";
import { useShell } from "../hub/shellCopy";
import { useClient } from "../rpc/context";
import type { DetectedAgents, LlamaStatus, ModelDownloadNotice, SaveResult, Suggestion } from "../rpc/types";
import { openSession, refreshSessions, useAppStore } from "../state/store";
import { showConversations } from "../workspace/openConversation";
import { AccountChoices, KeyServiceForm } from "./AddModelDialog";
import { DependencyDialog } from "./DependencyDialog";
import { ImportPage } from "./ImportPage";
import { StitchBand } from "./StitchBand";

const GIB = 1024 ** 3;
const fill = (text: string, values: Record<string, string | number>) =>
  Object.entries(values).reduce((out, [key, value]) => out.replace(`{${key}}`, String(value)), text);

type Step = "model" | "import" | "ready";
type Way = "account" | "local" | "key";

/** One stitch per step, sewn as the person moves on: the app's mark, used as the progress of setup. */
function Stitches({ steps, current }: { steps: Step[]; current: number }) {
  return <ol className="stitches" aria-label={`${current + 1} / ${steps.length}`}>
    {steps.map((step, index) => <li key={step} data-state={index < current ? "done" : index === current ? "current" : "todo"}>
      <svg viewBox="0 0 10 10" aria-hidden="true"><path d="M5 0.6 9.4 5 5 9.4 0.6 5Z" /></svg>
    </li>)}
  </ol>;
}

function LocalModel({ onReady }: { onReady: () => void }) {
  const t = useShell();
  const client = useClient();
  const [llama, setLlama] = useState<LlamaStatus | null>(null);
  const [suggestion, setSuggestion] = useState<Suggestion | null | undefined>(undefined);
  const [installing, setInstalling] = useState(false);
  const [download, setDownload] = useState<ModelDownloadNotice | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    client.call<LlamaStatus>("llama.status", {}).then((status) => { if (live) setLlama(status); }).catch(() => undefined);
    client.call<Suggestion[]>("models.suggest", { task: "everyday" }).then((list) => { if (live) setSuggestion(list?.[0] ?? null); }).catch(() => { if (live) setSuggestion(null); });
    const off = client.on((notice) => { if (notice.method === "model_download") setDownload(notice.params.state === "progress" ? notice.params : null); });
    return () => { live = false; off(); };
  }, [client]);
  const start = async () => {
    if (!suggestion) return;
    setBusy(true); setError(null);
    try {
      await client.call("models.download", { repo: suggestion.repo, variant: suggestion.variant, mmproj: false });
      useAppStore.setState({ agents: await client.call<string[]>("agents.list", {}) });
      onReady();
    } catch (caught) { setError((caught as Error).message); }
    finally { setBusy(false); }
  };
  const share = download?.progress ? download.progress.bytes / Math.max(1, download.progress.total) : null;
  return <div className="setup-panel">
    {llama && !llama.installed ? <>
      <p>{t.setup.prepare}</p>
      <button type="button" className="primary" onClick={() => setInstalling(true)}>{copy.modelSetup.installLlama}</button>
    </> : suggestion === undefined ? <p role="status">{copy.workspace.loading}</p> : suggestion === null ? <p className="help">{copy.onboarding.noSuggestion}</p> : <>
      <b>{suggestion.family}</b>
      <p className="help">{copy.models.fit[suggestion.estimate.fit]}</p>
      {busy || download ? <div role="status" className="setup-download">
        <span>{fill(copy.onboarding.downloading, { name: suggestion.family })} {share !== null ? `${Math.round(share * 100)}%` : ""}</span>
        <progress max={1} value={share ?? undefined} />
        <button type="button" className="quiet" onClick={() => void client.call("models.download_cancel", {}).catch(() => undefined)}>{copy.models.cancelDownload}</button>
      </div> : <button type="button" className="primary" onClick={() => void start()}>{copy.models.download} ({(suggestion.size / GIB).toFixed(1)} GB)</button>}
    </>}
    {error ? <p role="alert">{error}</p> : null}
    {installing ? <DependencyDialog id="ggml.llamacpp" onClose={(done) => {
      setInstalling(false);
      if (done) client.call<LlamaStatus>("llama.status", {}).then(setLlama).catch(() => undefined);
    }} /> : null}
  </div>;
}

export function Onboarding({ sources, onDone }: { sources: boolean; onDone: () => void }) {
  const t = useShell();
  const client = useClient();
  const agents = useAppStore((state) => state.agents);
  const status = useAppStore((state) => state.status);
  const steps: Step[] = sources ? ["model", "import", "ready"] : ["model", "ready"];
  const [index, setIndex] = useState(0);
  const [way, setWay] = useState<Way | null>(null);
  const [detected, setDetected] = useState<DetectedAgents | null>(null);
  const [agent, setAgent] = useState("");
  // The assistant that was just added isn't in the list until the service has started again.
  const [waiting, setWaiting] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const before = useRef<string[]>([]);
  const step = steps[index];

  useEffect(() => {
    let live = true;
    client.call<DetectedAgents>("agents.detect", {}).then((found) => { if (live) setDetected(found); }).catch(() => undefined);
    return () => { live = false; };
  }, [client]);
  const hasAccount = Boolean(detected?.claude || (detected?.node && detected.acpScripts?.length));
  useEffect(() => {
    if (!waiting) return;
    const added = agents.find((name) => !before.current.includes(name));
    if (added) { setAgent(added); setWaiting(false); }
  }, [agents, waiting]);
  // If the list never changes, for example when an assistant was saved over an older one, setup still goes on.
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setWaiting(false), 15_000);
    return () => clearTimeout(timer);
  }, [waiting]);

  const next = () => { setError(null); setIndex((current) => Math.min(current + 1, steps.length - 1)); };
  const saved = (_result: SaveResult) => {
    before.current = useAppStore.getState().agents;
    setWaiting(true);
    // The service reads its assistants when it starts; nothing else is running yet during setup.
    client.call("service.shutdown", {}).catch(() => undefined);
    next();
  };
  const finish = async () => {
    try { await client.call("onboarding.done", {}); onDone(); }
    catch (caught) { setError((caught as Error).message); }
  };
  const selected = agents.includes(agent) ? agent : agents[0] ?? "";
  const start = async () => {
    if (!selected || starting) return;
    setStarting(true); setError(null);
    try {
      const project = useAppStore.getState().projects[0] ?? null;
      const session = await client.call<{ id: number }>("sessions.create", { project_id: project?.id ?? null, agent: selected });
      useAppStore.setState({ preferredAgent: selected });
      await refreshSessions(client).catch(() => undefined);
      if (await showConversations()) openSession(client, session.id);
      await finish();
    } catch (caught) { setError((caught as Error).message); }
    finally { setStarting(false); }
  };
  const ways: { id: Way; icon: LucideIcon; title: string; help: string }[] = [
    { id: "account", icon: UserRound, title: t.setup.account, help: t.setup.accountHelp },
    { id: "local", icon: Cpu, title: t.setup.local, help: t.setup.localHelp },
    { id: "key", icon: KeyRound, title: t.setup.key, help: t.setup.keyHelp },
  ];

  return <div className="onboarding" role="dialog" aria-modal="true" aria-labelledby="onboarding-title">
    <StitchBand />
    <div className="onboarding-column">
      <header>
        <h1 id="onboarding-title">{t.setup.title}</h1>
        <Stitches steps={steps} current={index} />
      </header>
      <section className="onboarding-step" aria-live="polite">
        {step === "model" ? <>
          <h2>{t.setup.choose}</h2>
          <p className="help">{t.setup.chooseHelp}</p>
          <div className="setup-ways" role="radiogroup" aria-label={t.setup.choose}>
            {ways.map(({ id, icon: Icon, title, help }) => <div key={id} className="setup-way" data-open={way === id}>
              <button type="button" role="radio" aria-checked={way === id} onClick={() => setWay(id)}>
                <span className="add-card-icon" aria-hidden="true"><Icon size={22} /></span>
                <span><b>{title}</b><small>{help}</small></span>
                {id === "account" && hasAccount ? <span className="setup-badge">{t.setup.recommended}</span> : null}
              </button>
              {way === id ? <div className="setup-way-body">
                {id === "account" ? <AccountChoices onSaved={saved} /> : id === "key" ? <KeyServiceForm onSaved={saved} /> : <LocalModel onReady={next} />}
              </div> : null}
            </div>)}
          </div>
        </> : null}

        {step === "import" ? <>
          <h2>{t.setup.bring}</h2>
          <p className="help">{copy.onboarding.importBody}</p>
          {status === "connected" ? <ImportPage /> : <p role="status">{t.setup.waiting}</p>}
        </> : null}

        {step === "ready" ? <>
          <h2>{t.setup.ready}</h2>
          <p className="help">{t.setup.readyHelp}</p>
          {waiting || status !== "connected" ? <p role="status">{t.setup.waiting}</p> : null}
          {agents.length > 1 && !waiting ? <select aria-label={copy.agents.tab} value={selected} onChange={(event) => setAgent(event.target.value)}>
            {agents.map((name) => <option key={name} value={name}>{agentLabel(name).replace(/^local:/, "")}</option>)}
          </select> : null}
          <button type="button" className="primary" disabled={!agents.length || waiting || starting} onClick={() => void start()}>{copy.onboarding.start}</button>
        </> : null}
        {error ? <p role="alert">{error}</p> : null}
      </section>
      <nav className="onboarding-nav">
        {index > 0 ? <button type="button" className="quiet" onClick={() => setIndex(index - 1)}>{copy.onboarding.back}</button> : <span />}
        <button type="button" className="quiet" onClick={() => (step === "ready" ? void finish() : next())}>{step === "import" ? copy.onboarding.next : copy.onboarding.skip}</button>
      </nav>
    </div>
  </div>;
}
