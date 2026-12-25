import {ArrowLeft} from "lucide-react";
import {useState} from "react";
import {copy} from "../../copy";
import {useHubFocus} from "../../hub/focus";
import {useShell} from "../../hub/shellCopy";
import {useClient} from "../../rpc/context";
import type {Project} from "../../rpc/types";
import {useAppStore} from "../../state/store";
import {navigateWorkspace, useWorkspace} from "../../workspace/store";
import {CalendarPage} from "../hub/CalendarPage";
import {ComparePage} from "../hub/ComparePage";
import {EmailPage} from "../hub/EmailPage";
import {ResearchPage} from "../hub/ResearchPage";
import {SchedulePage} from "../hub/SchedulePage";
import {DocumentsPage} from "./DocumentsPage";
import {DocumentSurface} from "./DocumentSurface";
import {TasksPage} from "./TasksPage";
import {AgendaTabs, sectionOf} from "./WorkspaceNav";

/** Documents and tasks live in a project. With none yet, one press makes the first and opens the page. */
function FirstProject({area}: {area: "documents" | "tasks"}) {
  const t = useShell();
  const rpc = useClient();
  const {cache} = useWorkspace();
  const [error, setError] = useState(false);
  const [creating, setCreating] = useState(false);
  const create = async () => {
    if (creating) return;
    setCreating(true); setError(false);
    try {
      const project = await rpc.call<Project>("projects.create", {name: copy.defaultProject, path: null});
      useAppStore.setState((state) => ({projects: [...state.projects.filter((candidate) => candidate.id !== project.id), project]}));
      await navigateWorkspace({...cache.selection, projectId: project.id, itemId: null});
    } catch { setError(true); } finally { setCreating(false); }
  };
  return (
    <div className="workspace-no-project">
      <h1>{area === "documents" ? copy.workspace.emptyDocuments : copy.workspace.emptyTasks}</h1>
      <p>{area === "documents" ? copy.workspace.emptyDocumentsHelp : copy.workspace.emptyTasksHelp}</p>
      <button type="button" className="primary" disabled={creating} onClick={() => void create()}>{t.startHere}</button>
      {error ? <p role="alert">{copy.workspace.projectError}</p> : null}
    </div>
  );
}

function ProjectWork({area}: {area: "documents" | "tasks"}) {
  const {cache, navigationError} = useWorkspace();
  const selection = cache.selection;
  const projects = useAppStore((state) => state.projects);
  if (selection.projectId === null) return <FirstProject area={area} />;
  return (
    <>
      {projects.length > 1 ? (
        <header className="workspace-project">
          <label>{copy.workspace.project}
            <select aria-label={copy.workspace.project} value={selection.projectId} onChange={(event) => void navigateWorkspace({...selection, projectId: Number(event.target.value), itemId: null})}>
              {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
          </label>
        </header>
      ) : null}
      {navigationError ? <p className="workspace-notice" role="alert">{copy.workspace.navigationBlocked}</p> : null}
      {area === "tasks"
        ? <TasksPage key={selection.projectId} projectId={selection.projectId} />
        : <DocumentsPage key={`${selection.projectId}/documents`} projectId={selection.projectId} renderEditor={(item) => <DocumentSurface key={item.id} item={item} />} />}
    </>
  );
}

export function WorkspaceShell() {
  const t = useShell();
  const {cache} = useWorkspace();
  const researchFocus = useHubFocus((state) => state.researchId);
  const {area} = cache.selection;
  const openAccounts = () => useAppStore.setState({settingsPage: "accounts"});
  return (
    <div className="workspace-shell" data-area={area}>
      {sectionOf(area) === "agenda" ? <AgendaTabs /> : null}
      {area === "research" || area === "compare" ? (
        <button type="button" className="workspace-return" onClick={() => void navigateWorkspace({...cache.selection, area: "conversations", itemId: null})}>
          <ArrowLeft size={16} aria-hidden="true" />{t.back}
        </button>
      ) : null}
      {area === "schedule" ? <SchedulePage />
        : area === "calendar" ? <CalendarPage />
        : area === "email" ? <EmailPage onOpenSettings={openAccounts} />
        : area === "research" ? <ResearchPage onOpenSettings={openAccounts} focus={researchFocus} />
        : area === "compare" ? <ComparePage />
        : area === "documents" || area === "tasks" ? <ProjectWork area={area} /> : null}
    </div>
  );
}
