import {Mic, Settings2} from "lucide-react";
import {useEffect, useState} from "react";
import {toast} from "../hub/toast";
import {askVoice, chosenAgent, toggleVoice, useVoice} from "../hub/voice";
import {useVoiceCopy} from "../hub/voiceCopy";
import {useClient} from "../rpc/context";
import {useAppStore} from "../state/store";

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

export function VoiceDialog() {
  const t = useVoiceCopy();
  const client = useClient();
  const {status, open, line, error} = useVoice();
  const [picked, setPicked] = useState<string | null>(null);
  const [sure, setSure] = useState(false);
  useEffect(() => setSure(false), [open]);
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
  const local = choices.find((choice) => choice.agent === agent)?.local;
  const start = async () => { if (await askVoice(client, "start", {agent})) close(); };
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
              <select value={agent ?? ""} disabled={phase !== "off"} onChange={(event) => setPicked(event.target.value)}>
                {choices.map((choice) => <option key={choice.agent} value={choice.agent}>{choice.local ? `${choice.model} (${t.local})` : `${choice.agent} (${choice.model})`}</option>)}
              </select>
            </label>
            {local ? <p>{t.localNote}</p> : null}
          </> : null}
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
