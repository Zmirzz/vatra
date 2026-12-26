import {Cloud, Laptop, Mic, Settings2} from "lucide-react";
import {useEffect, useState} from "react";
import {toast} from "../hub/toast";
import {LOCAL, askVoice, chosenAgent, toggleVoice, useVoice} from "../hub/voice";
import {useVoiceCopy} from "../hub/voiceCopy";
import {useClient} from "../rpc/context";
import {useAppStore} from "../state/store";

const gb = (bytes: number) => (bytes / 1024 ** 3).toFixed(1);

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
  const {status, open, progress, error} = useVoice();
  const [where, setWhere] = useState<"here" | "online" | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const [sure, setSure] = useState(false);
  useEffect(() => { setSure(false); setWhere(null); setPicked(null); setTyped(null); }, [open]);
  const close = () => useVoice.setState({open: false, error: null});
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") close(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  if (!open || !status) return null;

  const {phase, installed, choices, local, sizes} = status;
  const last = chosenAgent(status);
  const here = where ? where === "here" : last ? last === LOCAL : local.possible;
  const choice = choices.find((candidate) => candidate.agent === (picked ?? last)) ?? choices[0];
  const model = typed ?? (choice && choice.agent === status.agent && status.model ? status.model : choice?.suggested ?? choice?.model ?? "");
  const usable = here ? local.possible : Boolean(choice);
  const ready = here ? local.installed : installed;
  const start = async () => { if (await askVoice(client, "start", here ? {agent: LOCAL, model: null} : {agent: choice.agent, model: model.trim() || null})) close(); };
  const remove = async () => { if (await askVoice(client, "remove")) { close(); toast(t.removed); } };
  const addAi = () => { close(); useAppStore.setState({settingsPage: "agents"}); };

  return (
    <div className="dialog-backdrop">
      <div role="dialog" aria-modal="true" aria-labelledby="voice-title" className="dialog voice-dialog">
        <h2 id="voice-title">{t.name} <span className="voice-tag">{t.experimental}</span></h2>
        {phase === "installing" ? <>
          <p>{t.settingUp}</p>
          <progress max={1} value={progress ? progress.bytes / Math.max(1, progress.total) : 0} aria-label={t.settingUp} />
          <p role="status">{!progress ? t.starting : progress.bytes >= progress.total ? t.unpacking : t.progress(gb(progress.bytes), gb(progress.total))}</p>
        </> : phase === "on" ? <p>{t.isOn}</p> : <>
          <p>{t.intro} {t.experimentalHelp}</p>
          <div className="voice-ways" role="radiogroup" aria-label={t.who}>
            <h3>{t.who}</h3>
            <button type="button" role="radio" aria-checked={here} disabled={!local.possible} onClick={() => setWhere("here")}>
              <Laptop size={20} aria-hidden="true" />
              <span><b>{t.here}</b><small>{local.possible ? t.hereHelp : t.hereMissing}</small></span>
              {local.possible ? <em>{local.installed ? t.ready : t.download(gb(sizes.local))}</em> : null}
            </button>
            <button type="button" role="radio" aria-checked={!here} onClick={() => setWhere("online")}>
              <Cloud size={20} aria-hidden="true" />
              <span><b>{t.online}</b><small>{choices.length ? t.onlineHelp : t.onlineMissing}</small></span>
              <em>{installed ? t.ready : t.download(gb(sizes.online))}</em>
            </button>
          </div>
          {!here && choice ? <>
            {choices.length > 1 ? (
              <label>{t.ai}
                <select value={choice.agent} onChange={(event) => { setPicked(event.target.value); setTyped(null); }}>
                  {choices.map((candidate) => <option key={candidate.agent} value={candidate.agent}>{candidate.agent}</option>)}
                </select>
              </label>
            ) : null}
            <ModelField agent={choice.agent} value={model} suggested={choice.suggested} onChange={setTyped} />
          </> : null}
          {!ready ? <><h3>{t.know}</h3><ul>{t.facts.map((fact) => <li key={fact}>{fact}</li>)}</ul></> : null}
        </>}
        {error ? <div role="alert">{error}</div> : null}
        <div className="dialog-actions">
          {installed && phase === "off" ? <button type="button" className="quiet voice-remove" onClick={() => (sure ? void remove() : setSure(true))}>{sure ? t.removeSure : t.remove}</button> : null}
          {phase === "installing" ? <button type="button" className="quiet voice-remove" onClick={() => void client.call("voice.cancel", {}).catch(() => undefined)}>{t.stopDownload}</button> : null}
          <button type="button" className="quiet" onClick={close}>{phase === "installing" ? t.hide : phase === "off" ? t.cancel : t.close}</button>
          {phase === "on" ? <button type="button" className="primary" onClick={() => void askVoice(client, "stop").then((ok) => { if (ok) close(); })}>{t.turnOff}</button>
            : phase === "installing" ? null
            : !usable ? <button type="button" className="primary" onClick={addAi}>{t.addAi}</button>
            : ready ? <button type="button" className="primary" disabled={phase === "starting"} onClick={() => void start()}>{phase === "starting" ? t.starting : t.turnOn}</button>
            : <button type="button" className="primary" onClick={() => void askVoice(client, "install", {consent: true, local: here})}>{t.setUp}</button>}
        </div>
      </div>
    </div>
  );
}
