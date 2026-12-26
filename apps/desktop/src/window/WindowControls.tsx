import {useEffect, useState} from "react";
import {usePreferences} from "../settings/preferences";

const TEXT = {
  en: {minimize: "Minimize", maximize: "Maximize", restore: "Restore", close: "Close"},
  ro: {minimize: "Minimizează", maximize: "Maximizează", restore: "Restabilește", close: "Închide"},
};
/** How much of the top edge moves the window, like the title bar it replaces. */
const DRAG_HEIGHT = 54;
/** Pressing any of these is meant for them, not for the window. */
const NOT_WINDOW = "button, a, input, select, textarea, summary, label, [contenteditable], [role=button], [role=option], [role=separator], .dialog, .hub-dialog, .palette-backdrop, .picker-popup, .menu-popup, .toast-host, .inspector-resize";

/** Whether a press at this height, on this element, takes hold of the window. */
export const holdsWindow = (target: EventTarget | null, y: number): boolean => y < DRAG_HEIGHT && target instanceof Element && !target.closest(NOT_WINDOW);

const appWindow = async () => (await import("@tauri-apps/api/window")).getCurrentWindow();

/**
 * Minimize, maximize and close, in the corner of the app instead of in a title bar of Windows. It has a root of its
 * own, so the window can still be moved and closed while the app starts or when a page breaks.
 */
export function WindowControls() {
  const t = TEXT[usePreferences((state) => state.preferences.language) === "ro" ? "ro" : "en"];
  const [maximized, setMaximized] = useState(false);
  useEffect(() => {
    let live = true;
    let off: (() => void) | undefined;
    const read = async () => { const now = await (await appWindow()).isMaximized(); if (live) setMaximized(now); };
    void appWindow().then(async (win) => {
      await read();
      const stop = await win.onResized(() => void read());
      if (live) off = stop; else stop();
    }).catch(() => undefined);
    const onMouseDown = (event: MouseEvent) => {
      if (event.button !== 0 || !holdsWindow(event.target, event.clientY)) return;
      event.preventDefault();
      void appWindow().then((win) => (event.detail === 2 ? win.toggleMaximize() : win.startDragging())).catch(() => undefined);
    };
    window.addEventListener("mousedown", onMouseDown);
    return () => { live = false; off?.(); window.removeEventListener("mousedown", onMouseDown); };
  }, []);
  const act = (what: "minimize" | "toggleMaximize" | "close") => void appWindow().then((win) => win[what]()).catch(() => undefined);
  const size = maximized ? t.restore : t.maximize;
  return (
    <div className="window-controls" role="group" aria-label="Vatra">
      <button type="button" aria-label={t.minimize} title={t.minimize} onClick={() => act("minimize")}><svg viewBox="0 0 10 10" aria-hidden="true"><path d="M0 5.5h10" /></svg></button>
      <button type="button" aria-label={size} title={size} onClick={() => act("toggleMaximize")}>
        <svg viewBox="0 0 10 10" aria-hidden="true">{maximized ? <path d="M.5 2.5h7v7h-7zM2.5 2.5v-2h7v7h-2" /> : <path d="M.5.5h9v9h-9z" />}</svg>
      </button>
      <button type="button" className="window-close" aria-label={t.close} title={t.close} onClick={() => act("close")}><svg viewBox="0 0 10 10" aria-hidden="true"><path d="m0 0 10 10M10 0 0 10" /></svg></button>
    </div>
  );
}
