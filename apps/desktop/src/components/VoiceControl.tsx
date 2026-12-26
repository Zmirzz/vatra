import {Mic, Settings2} from "lucide-react";
import {useEffect, useState} from "react";
import {toast} from "../hub/toast";
import {askVoice, chosenAgent, toggleVoice, useVoice} from "../hub/voice";
import {useVoiceCopy} from "../hub/voiceCopy";
import {useClient} from "../rpc/context";
import type {InstalledModel, LlamaStatus, ModelDownloadNotice, Suggestion} from "../rpc/types";
import {useAppStore} from "../state/store";
import {DependencyDialog} from "./DependencyDialog";
import {DownloadProgress} from "./LocalAi";

/** One press turns voice control on or off. The first press explains it and sets it up. */
export function VoiceButton() {
  const t = useVoiceCopy();
  const client = useClient();
  const status = useVoice((state) => state.status);
  if (!status?.supported) return null;
  const {phase} = status;
  const word = phase === "on" ? t.on : phase === "starting" ? t.starting : phase === "installing" ? t.installing : null;
  return (
    <div className="voice-row" data-on={phase === "on"}>
      <button type="button" className="voice-toggle" aria-pressed={phase === "on"} onClick={() => toggleVoice(client)}>
        <Mic size={18} aria-hidden="true" />{t.name}{word ? <small>{word}</small> : null}
      </button>
      {status.installed ? (
        <button type="button" className="icon" aria-label={t.options} title={t.options} onClick={() => useVoice.setState({open: true, error: null})}>
          <Settings2 size={16} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}

/** The local model that does this best while staying quick here; not the general suggestion of the models page. Gone once it is here. */
function LocalSuggestion({onReady}: {onReady: (agent: string) => void}) {
  const t = useVoiceCopy();
  const client = useClient();
  const [item, setItem] = useState<Suggestion | null>(null);
  const [notice, setNotice] = useState<ModelDownloadNotice | null>(null);
  const [getting, setGetting] = useState(false);
  const [needsEngine, setNeedsEngine] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([client.call<Suggestion | null>("voice.suggest", {}), client.call<InstalledModel[]>("models.installed", {})]).then(([best, have]) => {
      if (live && best?.repo && !have?.some((model) => model.repo === best.repo && !model.missing)) setItem(best);
    }).catch(() => undefined);
    const off = client.on((event) => { if (event.method === "model_download") setNotice(event.params.state === "progress" ? event.params : null); });
    return () => { live = false; off(); };
  }, [client]);
  if (!item) return null;

  const name = item.family;
  const download = async () => {
    setGetting(true); setError(null);
    try {
      await client.call("models.download", {repo: item.repo, variant: item.variant, mmproj: true});
      const have = await client.call<InstalledModel[]>("models.installed", {});
      const agents = await client.call<string[]>("agents.list", {});
      if (agents) useAppStore.setState({agents});
      await askVoice(client, "status");
      const added = have.find((model) => model.repo === item.repo);
      setItem(null);
      if (added) onReady(added.agent);
    } catch (caught) {
      const why = (caught as Error).message;
      if (!/cancell?ed/i.test(why)) setError(why);
    } finally { setGetting(false); setNotice(null); }
  };
  const get = async () => {
    const engine = await client.call<LlamaStatus>("llama.status", {}).catch(() => null);
    if (engine && !engine.installed) setNeedsEngine(true); else void download();
  };
  return (
    <div className="voice-suggestion">
      {getting || notice ? <DownloadProgress name={name} notice={notice} /> : <>
        <div><b>{t.suggest(name)}</b><p>{t.suggestHelp}</p></div>
        <button type="button" onClick={() => void get()}>{t.get((item.size / 1024 ** 3).toFixed(1))}</button>
      </>}
      {error ? <p role="alert">{error}</p> : null}
      {needsEngine ? <DependencyDialog id="ggml.llamacpp" onClose={(done) => { setNeedsEngine(false); if (done) void download(); }} /> : null}
    </div>
  );
}

/** Any model of the service: from its own list when it has one, or typed. */
function ModelField({agent, value, suggested, onChange}: {agent: string; value: string; suggested?: string | null; onChange: (model: string) => void}) {
  const t = useVoiceCopy();
  const client = useClient();
  const [offered, setOffered] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    setOffered([]);
    client.call<string[]>("voice.models", {agent}).then((found) => { if (live) setOffered(found ?? []); }).catch(() => undefined);
    return () => { live = false; };
  }, [client, agent]);
  return <>
    <label>{t.model}
      <input type="text" list="voice-models" autoComplete="off" spellCheck={false} aria-describedby="voice-model-help" value={value} onChange={(event) => onChange(event.target.value)} />
    </label>
    <datalist id="voice-models">{offered.map((name) => <option key={name} value={name} />)}</datalist>
    <p id="voice-model-help" className="voice-help">{suggested && value === suggested ? t.suggestedHelp : t.modelHelp}</p>
    {suggested && value !== suggested ? <button type="button" className="voice-use" onClick={() => onChange(suggested)}>{t.useSuggested}</button> : null}
  </>;
}

export function VoiceDialog() {
  const t = useVoiceCopy();
  const client = useClient();
  const {status, open, line, error} = useVoice();
  const [picked, setPicked] = useState<string | null>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const [sure, setSure] = useState(false);
  useEffect(() => { setSure(false); setPicked(null); setTyped(null); }, [open]);
  const close = () => useVoice.setState({open: false, error: null});
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") close(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  if (!open || !status) return null;

  const {phase, installed, choices} = status;
  const agent = choices.find((choice) => choice.agent === picked)?.agent ?? chosenAgent(status) ?? choices[0]?.agent ?? null;
  const choice = choices.find((candidate) => candidate.agent === agent);
  const local = choice?.local;
  const model = typed ?? (agent === status.agent && status.model ? status.model : choice?.suggested ?? choice?.model ?? "");
  const start = async () => { if (await askVoice(client, "start", {agent, model: local ? null : model.trim() || null})) close(); };
  const remove = async () => { if (await askVoice(client, "remove")) { close(); toast(t.removed); } };
  const addAi = () => { close(); useAppStore.setState({settingsPage: "agents"}); };

  return (
    <div className="dialog-backdrop">
      <div role="dialog" aria-modal="true" aria-labelledby="voice-title" className="dialog voice-dialog">
        <h2 id="voice-title">{t.name}</h2>
        {phase === "installing" ? <>
          <p role="status">{t.settingUp}</p>
          {line ? <p className="voice-line">{line}</p> : null}
        </> : phase === "on" ? <p>{t.isOn}</p> : <>
          <p>{t.intro}</p>
          {!installed ? <>
            <h3>{t.know}</h3>
            <ul>{t.facts.map((fact) => <li key={fact}>{fact}</li>)}</ul>
            <p>{t.size}</p>
          </> : null}
          {choices.length === 0 ? <p>{t.noAi}</p> : installed ? <>
            <label>{t.chooseAi}
              <select value={agent ?? ""} disabled={phase !== "off"} onChange={(event) => { setPicked(event.target.value); setTyped(null); }}>
                {choices.map((choice) => <option key={choice.agent} value={choice.agent}>{choice.local ? `${choice.model} (${t.local})` : choice.agent}</option>)}
              </select>
            </label>
            {local ? <p>{t.localNote}</p> : agent ? <ModelField agent={agent} value={model} suggested={choice?.suggested} onChange={setTyped} /> : null}
          </> : null}
          {phase === "off" && (installed || choices.length === 0) ? <LocalSuggestion onReady={(added) => { setPicked(added); setTyped(null); }} /> : null}
        </>}
        {error ? <div role="alert">{error}</div> : null}
        <div className="dialog-actions">
          {installed && phase === "off" ? <button type="button" className="quiet voice-remove" title={t.removeHelp} onClick={() => (sure ? void remove() : setSure(true))}>{sure ? t.removeSure : t.remove}</button> : null}
          <button type="button" className="quiet" onClick={close}>{phase === "installing" ? t.hide : phase === "off" ? t.cancel : t.close}</button>
          {phase === "on" ? <button type="button" className="primary" onClick={() => void askVoice(client, "stop").then((ok) => { if (ok) close(); })}>{t.turnOff}</button>
            : phase === "installing" ? null
            : choices.length === 0 ? <button type="button" className="primary" onClick={addAi}>{t.addAi}</button>
            : installed ? <button type="button" className="primary" disabled={phase === "starting"} onClick={() => void start()}>{phase === "starting" ? t.starting : t.turnOn}</button>
            : <button type="button" className="primary" onClick={() => void askVoice(client, "install", {consent: true})}>{t.setUp}</button>}
        </div>
      </div>
    </div>
  );
}
