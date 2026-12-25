import { Check, Code, Download, Eye, FileText, Image, MessageCircle, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { copy } from "../copy";
import { knownModel, SPEED, useLocalCopy, type LocalCopy } from "../hub/localModels";
import { useClient } from "../rpc/context";
import type { Estimate, HardwareReport, InstalledModel, LlamaStatus, ModelDownloadNotice, Suggestion, Task } from "../rpc/types";
import { useAppStore } from "../state/store";
import { DependencyDialog } from "./DependencyDialog";

const GIB = 1024 ** 3;
const gb = (bytes: number) => { const value = bytes / GIB; return value >= 10 ? value.toFixed(0) : value.toFixed(1); };
/** More squares than this can't be counted at a glance, so each one stands for more memory. */
const MOST_SQUARES = 32;
const TASKS: { id: Task; icon: LucideIcon }[] = [{ id: "everyday", icon: MessageCircle }, { id: "longDocuments", icon: FileText }, { id: "vision", icon: Image }, { id: "coding", icon: Code }];

export type Memory = { fast: number; slow: number };
export function memoryOf(hardware: HardwareReport | null): Memory | null {
  if (!hardware) return null;
  const card = hardware.gpus.find((candidate) => !candidate.integrated);
  return { fast: card ? card.free ?? card.total : 0, slow: hardware.ram.available };
}

/** The computer's memory as countable squares: the graphics card first, then the slower rest, filled by the model. */
export function MemorySquares({ memory, estimate }: { memory: Memory; estimate: Estimate }) {
  const t = useLocalCopy().memory;
  const total = (memory.fast + memory.slow) / GIB;
  const unit = Math.max(1, Math.ceil(total / MOST_SQUARES));
  const fast = Math.round(memory.fast / GIB / unit), slow = Math.max(0, Math.round(memory.slow / GIB / unit));
  const wanted = Math.max(1, Math.round(estimate.needed / GIB / unit));
  // What the service worked out decides: rounding must never show a model spilling over when it fits, or the reverse.
  const used = estimate.fit === "gpu" ? Math.min(wanted, fast) : estimate.fit === "split" ? Math.min(Math.max(wanted, fast + 1), fast + slow) : Math.min(wanted, estimate.fit === "tooLarge" ? fast + slow : slow);
  const from = estimate.fit === "cpuOnly" ? fast : 0;
  const says = { gpu: t.fits, split: t.spills, cpuOnly: t.cpu, tooLarge: t.big }[estimate.fit];
  const zone = (start: number, count: number) => Array.from({ length: count }, (_, index) => <i key={index} data-used={start + index >= from && start + index < from + used} />);
  return (
    <div className="memory-map" data-fit={estimate.fit}>
      <div className="memory-squares" role="img" aria-label={`${t.used(gb(estimate.needed))}. ${says}`}>
        {fast > 0 ? <span className="memory-fast">{zone(0, fast)}</span> : null}
        <span className="memory-slow">{zone(fast, slow)}</span>
      </div>
      <p><b>{t.used(gb(estimate.needed))}.</b> {says}</p>
    </div>
  );
}

function MemoryKey({ memory }: { memory: Memory }) {
  const t = useLocalCopy().memory;
  const unit = Math.max(1, Math.ceil((memory.fast + memory.slow) / GIB / MOST_SQUARES));
  return (
    <p className="memory-key">
      {memory.fast > 0 ? <span data-zone="fast"><i />{t.fast}</span> : null}
      <span data-zone="slow"><i />{t.slow}</span>
      <span>{t.unit(unit)}</span>
    </p>
  );
}

function Meter({ name, level, says }: { name: string; level: number; says: string }) {
  return (
    <div className="model-meter">
      <span>{name}</span>
      <span className="model-dots" aria-hidden="true">{[1, 2, 3].map((dot) => <i key={dot} data-on={dot <= level} />)}</span>
      <b>{says}</b>
    </div>
  );
}

function timeLeft(seconds: number, t: LocalCopy): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  return minutes < 60 ? t.minutes(minutes) : t.hours(Math.floor(minutes / 60), minutes % 60);
}

/** One download from start to end: how far it is, how long it still takes, and a way to stop it. */
export function DownloadProgress({ name, notice }: { name: string; notice: ModelDownloadNotice | null }) {
  const t = useLocalCopy();
  const client = useClient();
  const progress = notice?.progress;
  const start = useRef<{ at: number; bytes: number } | null>(null);
  if (progress && !start.current) start.current = { at: Date.now(), bytes: progress.bytes };
  const seconds = start.current ? (Date.now() - start.current.at) / 1000 : 0;
  const pace = progress && start.current && seconds > 4 ? (progress.bytes - start.current.bytes) / seconds : 0;
  const share = progress ? Math.min(1, progress.bytes / Math.max(1, progress.total)) : 0;
  return (
    <div className="download-card" role="status">
      <div className="download-head">
        <span className="download-percent">{Math.floor(share * 100)}%</span>
        <div>
          <b>{t.steps.download}: {name}</b>
          <span>{progress ? t.progress(gb(progress.bytes), gb(progress.total)) : t.starting}{pace > 0 && progress ? `, ${t.left(timeLeft((progress.total - progress.bytes) / pace, t))}` : ""}</span>
        </div>
        <button type="button" className="quiet" onClick={() => void client.call("models.download_cancel", {}).catch(() => undefined)}><X size={16} aria-hidden="true" />{t.stop}</button>
      </div>
      <progress max={1} value={share} aria-label={name} />
      <small>{t.keep}</small>
    </div>
  );
}

type Wanted = { repo: string; variant: string; mmproj: boolean; name: string };

/**
 * Choosing and getting a model for this computer: what it is for, then up to three choices drawn against the
 * computer's own memory. One press does everything, including the program that runs models when it isn't here yet.
 */
export function LocalAi({ onReady, compact = false }: { onReady: (agent: string | null) => void; compact?: boolean }) {
  const t = useLocalCopy();
  const client = useClient();
  const [task, setTask] = useState<Task>("everyday");
  const [hardware, setHardware] = useState<HardwareReport | null>(null);
  const [llama, setLlama] = useState<LlamaStatus | null>(null);
  const [list, setList] = useState<Suggestion[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState<ModelDownloadNotice | null>(null);
  const [getting, setGetting] = useState<Wanted | null>(null);
  const [waiting, setWaiting] = useState<Wanted | null>(null);
  const [finished, setFinished] = useState<{ name: string; repo: string; agent: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [have, setHave] = useState<InstalledModel[]>([]);
  const names = useAppStore((state) => state.agents);
  // The list of assistants changes when a model arrives or is removed, here or on the page around this.
  useEffect(() => {
    let live = true;
    client.call<InstalledModel[]>("models.installed", {}).then((found) => { if (live) setHave(found ?? []); }).catch(() => undefined);
    return () => { live = false; };
  }, [client, names]);

  useEffect(() => {
    let live = true;
    client.call<HardwareReport>("hardware.get", {}).then((report) => { if (live) setHardware(report); }).catch(() => undefined);
    client.call<LlamaStatus>("llama.status", {}).then((status) => { if (live) setLlama(status); }).catch(() => undefined);
    const off = client.on((event) => { if (event.method === "model_download") setNotice(event.params.state === "progress" ? event.params : null); });
    return () => { live = false; off(); };
  }, [client]);
  useEffect(() => {
    let live = true;
    setList(null); setProblem(null);
    client.call<Suggestion[]>("models.suggest", { task }).then((found) => { if (live) setList(found ?? []); }).catch((caught: Error) => { if (live) setProblem(caught.message); });
    return () => { live = false; };
  }, [client, task, attempt]);

  const download = async (wanted: Wanted) => {
    setGetting(wanted); setError(null); setFinished(null);
    try {
      const before = useAppStore.getState().agents;
      await client.call("models.download", { repo: wanted.repo, variant: wanted.variant, mmproj: wanted.mmproj });
      const agents = (await client.call<string[]>("agents.list", {})) ?? before;
      useAppStore.setState({ agents });
      const agent = agents.find((name) => name.startsWith("local:") && !before.includes(name)) ?? null;
      setFinished({ name: wanted.name, repo: wanted.repo, agent });
    } catch (caught) {
      // Stopping it was the person's own choice, not a fault to report.
      const why = (caught as Error).message;
      if (!/cancell?ed/i.test(why)) setError(why);
    } finally { setGetting(null); setNotice(null); }
  };
  const get = (wanted: Wanted) => (llama && !llama.installed ? setWaiting(wanted) : void download(wanted));

  const memory = memoryOf(hardware);
  const running = notice ? knownModel(notice.repo)?.name ?? notice.repo.split("/").at(-1) ?? notice.repo : getting?.name;
  return (
    <div className="local-ai" data-compact={compact}>
      {running ? <DownloadProgress key={running} name={running} notice={notice} /> : null}
      {finished ? (
        <div className="download-done" role="status">
          <span aria-hidden="true"><Check size={22} /></span><b>{t.finished(finished.name)}</b>
          <button type="button" className="primary" onClick={() => onReady(finished.agent)}>{t.talk}</button>
        </div>
      ) : null}
      {error ? <p role="alert">{error}</p> : null}

      <div className="task-choice" role="radiogroup" aria-label={t.what}>
        <h3>{t.what}</h3>
        <div>
          {TASKS.map(({ id, icon: Icon }) => (
            <button key={id} type="button" role="radio" aria-checked={task === id} onClick={() => setTask(id)}><Icon size={compact ? 20 : 26} aria-hidden="true" />{t.tasks[id]}</button>
          ))}
        </div>
      </div>

      {list === null && !problem ? <p role="status" className="local-looking">{t.looking}</p> : null}
      {problem ? <p role="alert">{problem} <button type="button" onClick={() => setAttempt((count) => count + 1)}>{copy.retry}</button></p> : null}
      {list?.length === 0 ? <p className="help">{t.none}</p> : null}
      {list?.length ? (
        <ul className="model-choices">
          {(compact ? list.slice(0, 2) : list).map((item, index) => {
            const known = knownModel(item.repo);
            const name = known?.name ?? item.family;
            const sees = known?.sees ?? false;
            const speed = SPEED[item.estimate.fit];
            const shortOfDisk = hardware?.diskFree != null && hardware.diskFree < item.size;
            return (
              <li key={item.repo} className="model-choice" data-best={index === 0}>
                {index === 0 ? <span className="model-best">{t.best}</span> : null}
                <header><h4>{name}</h4>{known ? <small>{t.by(known.maker)}</small> : null}</header>
                <p>{known ? known[t.lang] : item.note}</p>
                <Meter name={t.speed} level={speed} says={t.speeds[speed]} />
                {known ? <Meter name={t.smart} level={known.strength} says={t.smarts[known.strength]} /> : null}
                {memory ? <MemorySquares memory={memory} estimate={item.estimate} /> : null}
                {sees ? <p className="model-sees"><Eye size={16} aria-hidden="true" />{t.sees}</p> : null}
                {item.lowQuality ? <p className="help">{t.lowQuality}</p> : null}
                {shortOfDisk ? <p role="alert">{t.noDisk(gb(hardware!.diskFree!))}</p> : null}
                {have.some((model) => model.repo === item.repo && model.variant === item.variant && !model.missing) ? <span className="model-have"><Check size={17} aria-hidden="true" />{t.have}</span> : <button type="button" className={index === 0 ? "primary" : "quiet"} disabled={Boolean(getting || notice || shortOfDisk)} onClick={() => get({ repo: item.repo, variant: item.variant, mmproj: sees, name })}>
                  <Download size={17} aria-hidden="true" />{t.get(gb(item.size))}
                </button>}
              </li>
            );
          })}
        </ul>
      ) : null}
      {memory && list?.length ? <MemoryKey memory={memory} /> : null}
      {llama && !llama.installed ? <p className="help">{t.engineMissing}</p> : null}
      {waiting ? <DependencyDialog id="ggml.llamacpp" onClose={(done) => {
        const wanted = waiting;
        setWaiting(null);
        if (!done) return;
        client.call<LlamaStatus>("llama.status", {}).then((status) => {
          setLlama(status);
          // The person already asked for the model; installing the program was only the way to it.
          if (status.installed) void download(wanted);
        }).catch((caught: Error) => setError(caught.message));
      }} /> : null}
    </div>
  );
}
