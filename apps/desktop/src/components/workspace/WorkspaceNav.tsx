import {CalendarDays, Files, Mail, MessageCircle} from "lucide-react";
import {useShell} from "../../hub/shellCopy";
import {useAppStore} from "../../state/store";
import {navigateWorkspace, useWorkspace} from "../../workspace/store";
import type {WorkspaceArea} from "../../workspace/types";

const AGENDA: WorkspaceArea[] = ["calendar", "tasks", "schedule"];

/** Which of the four sections a page belongs to. Research and compare are ways to ask, so they sit with conversations. */
export const sectionOf = (area: WorkspaceArea) => (AGENDA.includes(area) ? "agenda" : area === "email" || area === "documents" ? area : "conversations");

function useGo() {
  const {cache} = useWorkspace();
  const projects = useAppStore((state) => state.projects);
  const session = useAppStore((state) => state.sessions.find((candidate) => candidate.id === state.activeSessionId));
  return (area: WorkspaceArea) => void navigateWorkspace({
    area, projectId: cache.selection.projectId ?? session?.project_id ?? projects[0]?.id ?? null,
    itemId: area === cache.selection.area ? cache.selection.itemId : null,
  });
}

export function WorkspaceNav() {
  const t = useShell();
  const {cache} = useWorkspace();
  const go = useGo();
  const current = sectionOf(cache.selection.area);
  const sections = [
    {id: "conversations", area: "conversations", icon: MessageCircle}, {id: "agenda", area: "calendar", icon: CalendarDays},
    {id: "email", area: "email", icon: Mail}, {id: "documents", area: "documents", icon: Files},
  ] as const;
  return (
    <div className="workspace-nav" role="navigation" aria-label="Vatra">
      {sections.map(({id, area, icon: Icon}) => (
        <button type="button" key={id} aria-current={current === id ? "page" : undefined} onClick={() => go(area)}>
          <Icon size={19} aria-hidden="true" />{t.nav[id]}
        </button>
      ))}
    </div>
  );
}

/** The three pages of the agenda, side by side. */
export function AgendaTabs() {
  const t = useShell();
  const {cache} = useWorkspace();
  const go = useGo();
  return (
    <div className="agenda-tabs" role="navigation" aria-label={t.nav.agenda}>
      {(["calendar", "tasks", "schedule"] as const).map((area) => (
        <button type="button" key={area} aria-current={cache.selection.area === area ? "page" : undefined} onClick={() => go(area)}>{t.agenda[area]}</button>
      ))}
    </div>
  );
}
