import { ChevronRight, CircleAlert, Moon, PanelLeft, Search, Settings2, SquarePen, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { answerApproval } from "../conversation/answer";
import { agentLabel, approvalHeading, commandFitsInline, exactCommand, projectTint } from "../conversation/labels";
import { copy } from "../copy";
import { useClient } from "../rpc/context";
import type { ApprovalRequest, HistoryHit, ImportedConversation, Session } from "../rpc/types";
import { displayCombo } from "../settings/keybindings";
import { toggleMode, usePreferences } from "../settings/preferences";
import { refreshSessions, sessionGroups, useAppStore } from "../state/store";
import { ProjectRemover } from "./ProjectRemover";
import { useMore } from "../hub/moreCopy";
import { openConversation, showConversations } from "../workspace/openConversation";
import { Mark } from "./Mark";
import { UsageMeter } from "./UsageMeter";
import { VoiceButton } from "./VoiceControl";
import {WorkspaceNav} from "./workspace/WorkspaceNav";
import {useWorkspace} from "../workspace/store";

const normalize = (text: string) =>
  text
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toLowerCase();

function NeedsYou({ session, requests }: { session: Session; requests: ApprovalRequest[] }) {
  const client = useClient();
  const [error, setError] = useState<string | null>(null);
  // A session also waits when the agent asked a question, and then there is no request to allow.
  const request: ApprovalRequest | undefined = requests[0];

  const answer = async (allow: boolean) => {
    if (!request) return;
    setError(null);
    try {
      await answerApproval(client, request.id, allow);
    } catch (caught) {
      setError((caught as Error).message);
    }
  };

  return (
    <div className="needs">
      <button type="button" className="needs-title" onClick={() => openConversation(client, session.id)}>
        {session.title}
      </button>
      <small>{request ? approvalHeading(session.agent, request.tool) : copy.questions.heading}</small>
      {request && commandFitsInline(request.tool, request.arguments) ? (
        <>
          <code>{exactCommand(request.arguments)}</code>
          <div className="approval-actions">
            <button type="button" className="approve" onClick={() => answer(true)}>
              {copy.approvals.allow}
            </button>
            <button type="button" className="refuse" onClick={() => answer(false)}>
              {copy.approvals.refuse}
            </button>
          </div>
        </>
      ) : (
        <div className="approval-actions">
          <button type="button" className="approve" onClick={() => openConversation(client, session.id)}>
            {request ? copy.approvals.review : copy.questions.answer}
          </button>
        </div>
      )}
      {requests.length > 1 ? <small className="needs-more">{copy.approvals.more(requests.length - 1)}</small> : null}
      {error ? <div role="alert">{error}</div> : null}
    </div>
  );
}

function SessionLine({ session, live = false }: { session: Session; live?: boolean }) {
  const client = useClient();
  const active = useAppStore((state) => state.activeSessionId === session.id);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const remove = async () => {
    setError(null);
    try {
      await client.call("sessions.delete", { session_id: session.id });
      if (useAppStore.getState().activeSessionId === session.id) useAppStore.setState({ activeSessionId: null });
      await refreshSessions(client);
    } catch (caught) { setError(`${copy.chat.failed} ${(caught as Error).message}`); setAsking(false); }
  };
  return (
    <div className="line-row">
      <button type="button" className="line" aria-current={active} title={`${session.title}
${agentLabel(session.agent)}`} onClick={() => openConversation(client, session.id)}>
        {live ? <Mark size={13} stitching /> : null}
        <span className="line-name">{session.title}</span>
        {session.last_turn === "failed" ? (
          <span className="line-failed" role="img" aria-label={copy.turnFailed} title={copy.turnFailed}>
            <CircleAlert size={13} aria-hidden="true" />
          </span>
        ) : null}
      </button>
      {!live ? (
        <button type="button" className="line-delete" aria-label={copy.chat.delete} title={copy.chat.delete} onClick={() => setAsking(true)}>
          <Trash2 size={13} aria-hidden="true" />
        </button>
      ) : null}
      {asking ? (
        <div className="line-confirm" role="alertdialog" aria-label={copy.chat.delete}>
          <span>{copy.chat.confirm}</span>
          <div className="row">
            <button type="button" onClick={() => setAsking(false)}>{copy.chat.keep}</button>
            <button type="button" className="danger" onClick={() => void remove()}>{copy.chat.deleteNow}</button>
          </div>
        </div>
      ) : null}
      {error ? <div role="alert" className="help">{error}</div> : null}
    </div>
  );
}

function Area({ id, name, sessions }: { id: number; name: string; sessions: Session[] }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="area">
      {(() => {
        const head = (
          <button type="button" className="area-head" aria-expanded={open} onClick={() => setOpen(!open)}>
            <ChevronRight className="area-chevron" size={12} aria-hidden="true" />
            <span className="tile" style={{ background: projectTint(id) }} aria-hidden="true">
              {[...name][0]?.toUpperCase()}
            </span>
            {name}
            <span className="area-count">{sessions.length}</span>
          </button>
        );
        return id > 0 ? <ProjectRemover project={{ id, name }} conversations={sessions.length}>{head}</ProjectRemover> : head;
      })()}
      {open ? (
        <div role="group" aria-label={name} className="area-items">
          {sessions.map((session) => (
            <SessionLine key={session.id} session={session} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

type Props = { onOpenSettings?: () => void; onCollapse?: () => void; onOpenPalette?: () => void };

export function Sidebar({ onOpenSettings, onCollapse, onOpenPalette }: Props) {
  const more = useMore();
  const {cache}=useWorkspace();
  const client = useClient();
  const allSessions = useAppStore((state) => state.sessions);
  const approvals = useAppStore((state) => state.approvals);
  const questions = useAppStore((state) => state.questions);
  const projects = useAppStore((state) => state.projects);
  const status = useAppStore((state) => state.status);
  const newSessionKeys = usePreferences((state) => state.preferences.keybindings["session.new"]);
  const [query, setQuery] = useState("");
  const [history, setHistory] = useState<HistoryHit[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    setHistory([]); setHistoryError(null);
    if (!query.trim()) return;
    const timer = setTimeout(() => {
      client.call<HistoryHit[]>("history.search", { query, limit: 40 }).then((hits) => { if (current) setHistory(hits); }).catch((caught) => { if (current) setHistoryError(`${copy.transfer.searchFailed} ${caught.message}`); });
    }, 180);
    return () => { current = false; clearTimeout(timer); };
  }, [client, query]);
  const openImported = async (id: number) => {
    if (!(await showConversations())) return;
    useAppStore.setState({ activeSessionId: null, importedSession: null, openingImportedId: id }); setHistoryError(null);
    try {
      const importedSession = await client.call<ImportedConversation>("history.open_imported", { id });
      if (useAppStore.getState().openingImportedId === id) useAppStore.setState({ importedSession, openingImportedId: null });
    } catch (caught) { if (useAppStore.getState().openingImportedId === id) { useAppStore.setState({ openingImportedId: null }); setHistoryError((caught as Error).message); } }
  };

  const startNew = async () => {
    if (await showConversations()) useAppStore.setState({ activeSessionId: null, importedSession: null, openingImportedId: null });
  };

  const needle = normalize(query).replace(/[^\p{L}\p{N} ]/gu, "");
  const sessions = needle ? allSessions.filter((session) => normalize(session.title).includes(needle)) : allSessions;
  const groups = sessionGroups({ sessions, approvals, questions });
  // The open conversation already shows its own request, so the list doesn't ask the same thing twice.
  const activeId = useAppStore((state) => state.activeSessionId);
  const openId = cache.selection.area === "conversations" ? activeId : null;

  const directChats = groups.done.filter((session) => session.project_id == null);
  const areas = projects
    .map((project) => ({ project, items: groups.done.filter((session) => session.project_id === project.id) }))
    .filter((area) => area.items.length > 0);
  const emptyProjects = projects.filter((project) => !allSessions.some((session) => session.project_id === project.id));
  const known = new Set(projects.map((project) => project.id));
  const orphans = groups.done.filter((session) => session.project_id != null && !known.has(session.project_id));

  return (
    <nav className="side">
      <header className="side-head">
        <Mark size={24} />
        <span className="brand">Vatra</span>
        {onCollapse ? (
          <button type="button" className="icon" aria-label={copy.collapseSidebar} title={copy.collapseSidebar} onClick={onCollapse}>
            <PanelLeft size={18} aria-hidden="true" />
          </button>
        ) : null}
      </header>
      <button type="button" className="new-session" onClick={() => void startNew()}>
        <SquarePen size={18} aria-hidden="true" />
        {copy.newSession}
        <kbd>{displayCombo(newSessionKeys)}</kbd>
      </button>
      <WorkspaceNav/>
      <label className="search">
        <Search size={15} aria-hidden="true" />
        <input type="search" aria-label={copy.search} placeholder={copy.search} value={query} onChange={(event) => setQuery(event.target.value)} />
      </label>
      {status !== "connected" ? (
        <div role="status" className="connection">
          {status === "reconnecting" ? copy.reconnecting : copy.connecting}
        </div>
      ) : null}
      <div className="side-list">
        {historyError ? <p role="alert">{historyError}</p> : null}
        {query.trim() ? history.filter((hit) => hit.session.kind === "imported" || !sessions.some((session) => session.id === hit.session.id)).map((hit) => <button type="button" className="line history-hit" key={`${hit.session.kind}-${hit.session.id}`} title={hit.snippet} onClick={() => hit.session.kind === "imported" ? void openImported(hit.session.id) : openConversation(client, hit.session.id)}><span className="line-name">{hit.title}</span>{hit.session.kind === "imported" ? <small>{copy.transfer.imported}</small> : null}<small className="history-snippet">{hit.snippet}</small></button>) : null}
        {groups.waiting.map((session) => session.id === openId ? <SessionLine key={session.id} session={session} live /> : (
          <NeedsYou key={approvals.find((request) => request.session_id === session.id)?.id ?? `question-${session.id}`} session={session} requests={approvals.filter((request) => request.session_id === session.id)} />
        ))}
        {groups.working.length > 0 ? (
          <div role="group" aria-label={copy.working}>
            <div className="side-label">{copy.working}</div>
            {groups.working.map((session) => (
              <SessionLine key={session.id} session={session} live />
            ))}
          </div>
        ) : null}
        {directChats.length > 0 ? (
          <div role="group" aria-label={copy.chatsTitle}>
            <div className="side-label">{copy.chatsTitle}</div>
            {directChats.map((session) => (
              <SessionLine key={session.id} session={session} />
            ))}
          </div>
        ) : null}
        {areas.length > 0 ? (
          <div role="group" aria-label={copy.projectsTitle}>
            <div className="side-label">{copy.projectsTitle}</div>
            {areas.map(({ project, items }) => (
              <Area key={project.id} id={project.id} name={project.name} sessions={items} />
            ))}
          </div>
        ) : null}
        {(cache.selection.area === "documents" || cache.selection.area === "tasks") && emptyProjects.length > 0 ? (
          <div role="group" aria-label={copy.workspace.project}>
            <div className="side-label">{copy.workspace.project}</div>
            {emptyProjects.map((project) => <Area key={project.id} id={project.id} name={project.name} sessions={[]} />)}
          </div>
        ) : null}
        {orphans.length > 0 ? <Area id={0} name={copy.defaultProject} sessions={orphans} /> : null}
      </div>
      <VoiceButton />
      <UsageMeter />
      <footer className="side-foot">
        <button type="button" className="side-settings" onClick={onOpenSettings}>
          <Settings2 size={18} aria-hidden="true" />{copy.settings}
        </button>
        <span className="spacer" />
        {onOpenPalette ? (
          <button type="button" className="icon" aria-label={more.paletteOpen} title={`${more.paletteOpen} (Ctrl+Shift+P)`} onClick={onOpenPalette}>
            <Search size={18} aria-hidden="true" />
          </button>
        ) : null}
        <button type="button" className="icon" aria-label={copy.switchMode} title={copy.switchMode} onClick={toggleMode}>
          <Moon size={18} aria-hidden="true" />
        </button>
      </footer>
    </nav>
  );
}
