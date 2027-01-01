import { Cpu, Download, KeyRound, Server, UserRound } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { copy } from "../copy";
import { openExternal } from "../hub/openExternal";
import { useClient } from "../rpc/context";
import type { DetectedAgents, Provider, ProviderModel, SaveResult } from "../rpc/types";
import { useAppStore } from "../state/store";
import { AgentForm, RestartNotice } from "./AgentForm";
import { DependencyDialog } from "./DependencyDialog";
import { ProviderIcon } from "./ProviderIcon";

type Step = "choose" | "account" | "key" | "done";

function Card({ icon, title, help, onClick }: { icon: ReactNode; title: string; help: string; onClick: () => void }) {
  return (
    <button type="button" className="add-card" onClick={onClick}>
      <span className="add-card-icon" aria-hidden="true">{icon}</span>
      <span><b>{title}</b><small>{help}</small></span>
    </button>
  );
}

/** The way to add a model or an account from the model list: one choice, then only what that choice needs. */
export function AddModelDialog({ onClose }: { onClose: () => void }) {
  const [step, setStep] = useState<Step>("choose");
  const [result, setResult] = useState<SaveResult | null>(null);
  const [service, setService] = useState<string | undefined>();
  const running = useRunningServers();

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const open = (page: "models" | "import") => { useAppStore.setState({ settingsPage: page }); onClose(); };
  const saved = (saved: SaveResult) => { setResult(saved); setStep("done"); };

  return (
    <div className="dialog-backdrop">
      <div role="dialog" aria-modal="true" aria-labelledby="add-title" className="dialog add-dialog">
        <h2 id="add-title">{step === "account" ? copy.add.whichAccount : step === "done" ? copy.add.doneTitle : copy.add.title}</h2>

        {step === "choose" ? (
          <>
            <p className="help">{copy.add.intro}</p>
            <div className="add-cards">
              {running.map((server) => <Card key={server.id} icon={<Server size={18} />} title={copy.add.runningCard.title(server.name)} help={copy.add.runningCard.help(server.models)} onClick={() => { setService(server.id); setStep("key"); }} />)}
              <Card icon={<UserRound size={18} />} title={copy.add.accountCard.title} help={copy.add.accountCard.help} onClick={() => setStep("account")} />
              <Card icon={<KeyRound size={18} />} title={copy.add.keyCard.title} help={copy.add.keyCard.help} onClick={() => { setService(undefined); setStep("key"); }} />
              <Card icon={<Cpu size={18} />} title={copy.add.localCard.title} help={copy.add.localCard.help} onClick={() => open("models")} />
              <Card icon={<Download size={18} />} title={copy.add.bringCard.title} help={copy.add.bringCard.help} onClick={() => open("import")} />
            </div>
          </>
        ) : null}

        {step === "account" ? <AccountChoices onSaved={saved} /> : null}

        {step === "key" ? <KeyServiceForm key={service} initial={service} onSaved={saved} /> : null}

        {step === "done" ? (
          <>
            <p className="help">{copy.add.doneBody}</p>
            {result ? <RestartNotice runningTurns={result.runningTurns} onLater={onClose} /> : null}
          </>
        ) : null}

        <div className="dialog-actions">
          {step === "account" || step === "key" ? <button type="button" className="quiet" onClick={() => setStep("choose")}>{copy.add.back}</button> : null}
          <button type="button" className="quiet" onClick={onClose}>{copy.add.close}</button>
        </div>
      </div>
    </div>
  );
}

/** Programs like vLLM, Ollama and LM Studio that are serving models on this computer right now. */
function useRunningServers() {
  const client = useClient();
  const [running, setRunning] = useState<{ id: string; name: string; models: string[] }[]>([]);
  useEffect(() => {
    let live = true;
    const look = async () => {
      const providers = (await client.call<Provider[]>("agents.providers", {})) ?? [];
      const local = providers.filter((item) => item.modelsUrl?.startsWith("http://localhost:"));
      // One that isn't running refuses at once, which only means there is nothing to offer.
      const found = await Promise.all(local.map(async (item) => ({
        id: item.id, name: item.name,
        models: (await client.call<ProviderModel[]>("agents.provider_models", { provider: item.id }).catch(() => [])).map((model) => model.name),
      })));
      if (live) setRunning(found.filter((item) => item.models.length > 0));
    };
    look().catch(() => undefined);
    return () => { live = false; };
  }, [client]);
  return running;
}

/** The Claude and ChatGPT accounts already signed in on this computer, one press each. */
export function AccountChoices({ onSaved }: { onSaved: (result: SaveResult) => void }) {
  const client = useClient();
  const agents = useAppStore((state) => state.agents);
  const [detected, setDetected] = useState<DetectedAgents | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [needsNode, setNeedsNode] = useState(false);
  const [busy, setBusy] = useState<"claude" | "chatgpt" | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    client.call<DetectedAgents>("agents.detect", {}).then((found) => { if (live) setDetected(found); }).catch((caught: Error) => { if (live) setError(caught.message); });
    return () => { live = false; };
  }, [client]);
  const save = async (form: object, which: "claude" | "chatgpt") => {
    setBusy(which); setError(null);
    try { onSaved(await client.call<SaveResult>("agents.save", form)); }
    catch (caught) { setError((caught as Error).message); }
    finally { setBusy(null); }
  };
  const claudeReady = Boolean(detected?.claude);
  // Other companies' connectors can be in the same list, so the one for Codex is picked by its name.
  const connector = detected?.acpScripts.find(([name]) => /codex/i.test(name))?.[1];
  const codexReady = Boolean(detected?.node && connector);
  const codexHere = Boolean(detected?.codex || connector);
  const addCodex = async (found: DetectedAgents) => {
    setNeedsNode(false);
    if (!found.node) { setNeedsNode(true); return; }
    let script = found.acpScripts.find(([name]) => /codex/i.test(name))?.[1];
    if (!script) {
      setBusy("chatgpt"); setConnecting(true); setError(null);
      try {
        const after = await client.call<DetectedAgents>("agents.install_codex_adapter", { consent: true });
        setDetected(after);
        script = after.acpScripts.find(([name]) => /codex/i.test(name))?.[1];
        if (!script) throw new Error(copy.add.chatgptFailed);
      } catch (caught) { setError((caught as Error).message); setBusy(null); return; }
      finally { setConnecting(false); }
    }
    await save({ kind: "acp", name: "codex", node: found.node, script, subscription: true, managedAccount: false, codexBinary: null }, "chatgpt");
  };
  const claudeAdded = agents.includes("claude");
  const chatgptAdded = agents.includes("codex");
  return (
    <>
      <ul className="account-list">
        <li>
          <ProviderIcon provider="claude" size={24} />
          <div><b>{copy.add.claudeName}</b><small>{!detected ? copy.workspace.loading : claudeReady ? copy.add.claudeReady : copy.add.claudeMissing}</small></div>
          <button type="button" className="primary" disabled={!claudeReady || claudeAdded || busy !== null} onClick={() => detected?.claude && void save({ kind: "claude", binary: detected.claude }, "claude")}>
            {claudeAdded ? copy.add.alreadyAdded : busy === "claude" ? copy.add.adding : copy.add.useAccount}
          </button>
        </li>
        <li>
          <ProviderIcon provider="chatgpt" size={24} />
          <div><b>{copy.add.chatgptName}</b><small>{!detected ? copy.workspace.loading : connecting ? copy.add.chatgptConnecting : codexReady ? copy.add.chatgptReady : codexHere ? copy.add.chatgptConnector : copy.add.chatgptMissing}</small></div>
          <button type="button" className="primary" disabled={!detected || !codexHere || chatgptAdded || busy !== null} onClick={() => detected && void addCodex(detected)}>
            {chatgptAdded ? copy.add.alreadyAdded : connecting ? copy.add.connecting : busy === "chatgpt" ? copy.add.adding : codexReady ? copy.add.useAccount : copy.add.connect}
          </button>
        </li>
      </ul>
      {error ? <p role="alert">{error}</p> : null}
      {needsNode ? <DependencyDialog id="OpenJS.NodeJS.LTS" onClose={(done) => {
        setNeedsNode(false);
        if (done) client.call<DetectedAgents>("agents.detect", {}).then((found) => { setDetected(found); if (found.node) void addCodex(found); }).catch((caught: Error) => setError(caught.message));
      }} /> : null}
      <details>
        <summary>{copy.add.moreOptions}</summary>
        <AgentForm kinds={["claude", "acp"]} onSaved={onSaved} />
      </details>
    </>
  );
}

/** A service with a key: the service, the key, and a model already picked. The address and name wait under Details. */
export function KeyServiceForm({ onSaved, initial = "openrouter" }: { onSaved: (result: SaveResult) => void; initial?: string }) {
  const client = useClient();
  const [providers, setProviders] = useState<Provider[]>([]);
  const [provider, setProvider] = useState(initial);
  const [models, setModels] = useState<ProviderModel[]>([]);
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    client.call<Provider[]>("agents.providers", {}).then((list) => { if (live) setProviders(list); }).catch((caught: Error) => { if (live) setError(caught.message); });
    return () => { live = false; };
  }, [client]);
  const chosen = providers.find((candidate) => candidate.id === provider);
  useEffect(() => {
    setModels([]); setModel("");
    if (!chosen?.modelsUrl) return;
    let live = true;
    client.call<ProviderModel[]>("agents.provider_models", { provider: chosen.id }).then((list) => {
      if (!live) return;
      const usable = list.filter((item) => item.tools).sort((a, b) => Number(b.free) - Number(a.free) || a.name.localeCompare(b.name));
      setModels(usable);
      setModel(usable[0]?.id ?? "");
    }).catch(() => undefined);
    return () => { live = false; };
  }, [client, chosen]);

  const copilot = chosen?.driver === "copilot";
  useEffect(() => {
    if (!copilot || !key) return;
    let live = true;
    client.call<ProviderModel[]>("copilot.models", { key }).then((list) => {
      if (!live) return;
      const usable = list.filter((item) => item.tools);
      setModels(usable);
      setModel(usable[0]?.id ?? "");
    }).catch((caught: Error) => { if (live) setError(caught.message); });
    return () => { live = false; };
  }, [client, copilot, key]);

  const needsAddress = Boolean(chosen && !chosen.baseUrl && chosen.driver !== "anthropic");
  // A hosted service refuses every request without a key, so the model would only fail at the first message.
  const needsKey = copilot || Boolean(chosen?.keyUrl);
  const ready = Boolean(model.trim() && (!needsAddress || baseUrl.trim()) && (!needsKey || key.trim()));
  const submit = async () => {
    setBusy(true); setError(null);
    try {
      onSaved(await client.call<SaveResult>("agents.save", { kind: "model", name: name.trim() || provider, provider, baseUrl: chosen?.baseUrl ? undefined : baseUrl || undefined, model, key: key || undefined }));
      setKey("");
    } catch (caught) { setError((caught as Error).message); setBusy(false); }
  };

  return (
    <form className="agent-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <label>{copy.add.service}
        <select value={provider} onChange={(event) => setProvider(event.target.value)}>
          {providers.map((item) => <option key={item.id} value={item.id}>{item.id === "custom" ? copy.add.otherService : item.name}</option>)}
        </select>
      </label>
      {copilot ? <CopilotSignIn signedIn={Boolean(key)} onToken={setKey} /> : <label>{copy.add.key}
        <input type="password" aria-label={copy.add.key} autoComplete="new-password" value={key} onChange={(event) => setKey(event.target.value)} />
        <small>{copy.add.keyHelp} {chosen?.keyUrl ? <a href={chosen.keyUrl} target="_blank" rel="noreferrer">{copy.add.getKey}</a> : null}</small>
      </label>}
      <label>{copy.add.model}
        <input list="add-provider-models" aria-label={copy.add.model} value={model} onChange={(event) => setModel(event.target.value)} />
        <datalist id="add-provider-models">{models.slice(0, 400).map((item) => <option key={item.id} value={item.id}>{item.free ? `${item.name} (${copy.picker.tagFree})` : item.name}</option>)}</datalist>
        {models.length ? <small>{copy.add.modelHelp}</small> : null}
      </label>
      <details open={needsAddress || undefined}>
        <summary>{copy.add.details}</summary>
        {needsAddress ? <label>{copy.add.address}<input value={baseUrl} placeholder="https://…/v1" onChange={(event) => setBaseUrl(event.target.value)} /><small>{copy.add.addressHelp}</small></label> : null}
        <label>{copy.add.name}<input value={name} placeholder={provider} onChange={(event) => setName(event.target.value)} /><small>{copy.add.nameHelp}</small></label>
      </details>
      {error ? <p role="alert">{error}</p> : null}
      <div className="dialog-actions">
        <button type="submit" className="primary" disabled={!ready || busy}>{busy ? copy.add.adding : copy.add.addModel}</button>
      </div>
    </form>
  );
}

/** Signing in to GitHub Copilot: a short code to type on github.com, then the token comes back on its own. */
function CopilotSignIn({ signedIn, onToken }: { signedIn: boolean; onToken: (token: string) => void }) {
  const client = useClient();
  const [code, setCode] = useState<{ deviceCode: string; userCode: string; verificationUri: string; interval: number } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!code) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const ask = async (wait: number) => {
      timer = setTimeout(async () => {
        try {
          const answer = await client.call<{ state: string; token?: string; interval?: number }>("copilot.poll", { deviceCode: code.deviceCode });
          if (!live) return;
          if (answer.state === "waiting") void ask((answer.interval ?? wait) * 1000);
          else if (answer.state === "done" && answer.token) { onToken(answer.token); setCode(null); setMessage(copy.add.copilotDone); }
          else { setCode(null); setMessage(answer.state === "denied" ? copy.add.copilotDenied : copy.add.copilotExpired); }
        } catch (caught) { if (live) { setCode(null); setMessage((caught as Error).message); } }
      }, wait);
    };
    void ask(code.interval * 1000);
    return () => { live = false; clearTimeout(timer); };
  }, [client, code, onToken]);

  const start = async () => {
    setBusy(true); setMessage(null);
    try {
      const started = await client.call<{ deviceCode: string; userCode: string; verificationUri: string; interval: number }>("copilot.start", {});
      setCode(started);
      void openExternal(started.verificationUri).catch(() => undefined);
    } catch (caught) { setMessage((caught as Error).message); }
    setBusy(false);
  };

  return (
    <div className="copilot-signin">
      <small>{copy.add.copilotHelp}</small>
      {code ? (
        <>
          <p><span>{copy.add.copilotCode}</span> <b className="copilot-code" aria-live="polite">{code.userCode}</b></p>
          <p className="help">{copy.add.copilotWait} <a href={code.verificationUri} target="_blank" rel="noreferrer">{copy.add.copilotOpen}</a></p>
        </>
      ) : (
        <button type="button" className={signedIn ? "quiet" : "primary"} disabled={busy} onClick={() => void start()}>{signedIn ? copy.add.copilotAgain : copy.add.copilotSignIn}</button>
      )}
      {signedIn && !code ? <p className="help">{copy.add.copilotDone}</p> : message ? <p role="alert">{message}</p> : null}
    </div>
  );
}
