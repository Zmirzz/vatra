import {Mic, MicOff, X} from "lucide-react";
import {useEffect, useRef, useState} from "react";
import type {VoiceLive, VoiceMessage} from "../hub/voice";
import {useVoiceCopy, type VoiceCopy} from "../hub/voiceCopy";
import type {RpcClient} from "../rpc/client";
import {loadPreferences, usePreferences} from "../settings/preferences";
import {Hem, SewnMark, Weave} from "./Weave";
import "./voiceBar.css";

const invoke = async (command: string, params: Record<string, unknown>) => { if ("__TAURI_INTERNALS__" in window) await (await import("@tauri-apps/api/core")).invoke(command, params); };

/** These wait for yes or no. */
const ASKS: VoiceMessage["kind"][] = ["confirm", "confirmSeen", "confirmText"];

function words(message: VoiceMessage, t: VoiceCopy["bar"]): string {
  switch (message.kind) {
    case "pressed": case "opened": case "shown": case "confirm": case "confirmSeen": case "confirmText": case "wrote": case "moved": case "nothingChanged": case "alreadySo": case "set": return t[message.kind](message.name);
    case "problem": return message.text;
    default: return t[message.kind];
  }
}

/** The bar above everything: what Vatra hears and does, a question when it isn't sure, the microphone and the way out. */
export function VoiceBar({client}: {client: RpcClient}) {
  const t = useVoiceCopy().bar;
  const [live, setLive] = useState<VoiceLive>({microphone: false, speaking: false, working: true, heard: null, message: null});
  const box = useRef<HTMLDivElement>(null);
  const tell = (method: string, params: Record<string, unknown> = {}) => void client.call(method, params).catch(() => undefined);

  useEffect(() => {
    let newer = false;
    const off = client.on((notice) => { if (notice.method === "voice_live") { newer = true; setLive(notice.params); } });
    // Asked again on every connection. The answer can come after news that is already newer.
    const ask = () => { newer = false; client.call<VoiceLive>("voice.live", {}).then((now) => { if (now && !newer) setLive(now); }).catch(() => undefined); };
    const offStatus = client.onStatus((status) => { if (status === "connected") ask(); });
    ask();
    return () => { newer = true; off(); offStatus(); };
  }, [client]);
  useEffect(() => {
    // The language or the colours can change in the main window meanwhile.
    const again = () => usePreferences.setState({preferences: loadPreferences()});
    window.addEventListener("storage", again);
    return () => window.removeEventListener("storage", again);
  }, []);
  const {microphone} = live;
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    let live = true;
    const off: (() => void)[] = [];
    void import("@tauri-apps/api/event").then(async ({listen}) => {
      for (const stop of [await listen("vatra://voice-microphone", () => tell("voice.microphone", {on: !microphone})), await listen("vatra://voice-halt", () => tell("voice.halt"))]) live ? off.push(stop) : stop();
    }).catch(() => undefined);
    return () => { live = false; off.forEach((stop) => stop()); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, microphone]);
  useEffect(() => { void invoke("voice_bar_escape", {on: live.working}).catch(() => undefined); }, [live.working]);
  useEffect(() => { if (box.current) void invoke("voice_bar_height", {height: Math.ceil(box.current.getBoundingClientRect().height) + 16}).catch(() => undefined); }, [live, t]);

  const {message, heard, speaking, working, switching = false} = live;
  const main = speaking ? t.speaking : message ? words(message, t) : working ? t.working : microphone ? t.listening : t.idle;
  const small = speaking ? null : switching && message?.kind !== "gettingReady" ? t.comingBack : heard && (message || working) ? `“${heard}”` : microphone && !message ? t.hint : null;
  const drag = (event: React.MouseEvent) => {
    if (event.button !== 0 || (event.target as Element).closest("button") || !("__TAURI_INTERNALS__" in window)) return;
    void import("@tauri-apps/api/window").then(({getCurrentWindow}) => getCurrentWindow().startDragging()).catch(() => undefined);
  };
  const [leaving, setLeaving] = useState(false);
  const leave = () => {
    setLeaving(true);
    // It rolls up first; the service then closes the window.
    setTimeout(() => tell("voice.stop"), matchMedia?.("(prefers-reduced-motion: reduce)").matches ? 0 : 230);
  };
  const asks = !speaking && message !== null && ASKS.includes(message.kind);
  return (
    <div ref={box} className="voice-bar" data-leaving={leaving} data-asks={asks} data-switching={switching} data-working={working && !asks && !speaking && !switching} onMouseDown={drag}>
      {/* The knot is tied anew for each thing that was done. */}
      <span key={message && !working ? `${message.kind}${heard}` : "rest"} className="voice-bar-mark" data-tied={Boolean(message && !working && !asks)}><SewnMark /></span>
      {speaking ? <Weave client={client} label={t.speaking} /> : (
        <div className="voice-bar-words" role="status"><b key={main}>{main}</b>{small ? <small key={small}>{small}</small> : null}</div>
      )}
      {asks ? <>
        <button type="button" className="voice-bar-yes" onClick={() => tell("voice.answer", {yes: true})}>{t.yes}</button>
        <button type="button" className="voice-bar-no" onClick={() => tell("voice.answer", {yes: false})}>{t.no}</button>
      </> : null}
      <button type="button" className="voice-bar-icon" aria-pressed={microphone} aria-label={microphone ? t.micOff : t.micOn} title={`${microphone ? t.micOff : t.micOn} (Ctrl+Alt+G)`} onClick={() => tell("voice.microphone", {on: !microphone})}>
        {microphone ? <Mic size={18} aria-hidden="true" /> : <MicOff size={18} aria-hidden="true" />}
      </button>
      <button type="button" className="voice-bar-icon" aria-label={t.close} title={t.close} onClick={leave}><X size={18} aria-hidden="true" /></button>
      <span className="voice-bar-thread" aria-hidden="true" />
      {switching ? <span key={message?.kind} className="voice-bar-filling" aria-hidden="true" /> : null}
      {asks ? <Hem /> : null}
    </div>
  );
}
