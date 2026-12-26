import "@fontsource-variable/figtree";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { copy } from "./copy";
import { connect } from "./rpc/connection";
import { ClientProvider } from "./rpc/context";
import { applyPreferences, loadPreferences, systemPrefersDark, usePreferences } from "./settings/preferences";
import { attachClient } from "./state/store";
import "./styles.css";
import {attachConversationPersistence} from "./files/persistence";
import { WindowControls } from "./window/WindowControls";
import "./window/window.css";
import { VoiceBar } from "./window/VoiceBar";

// Applied before the first paint, so the window doesn't flash the wrong theme.
applyPreferences(loadPreferences(), document.documentElement, systemPrefersDark());
window.matchMedia?.("(prefers-color-scheme: dark)").addEventListener("change", () => {
  applyPreferences(usePreferences.getState().preferences, document.documentElement, systemPrefersDark());
});

/** The bar of voice control is a window of its own that shows only that. */
const isBar = location.search.includes("voice");
if (isBar) document.documentElement.dataset.voiceBar = "";
else if ("__TAURI_INTERNALS__" in window) {
  document.documentElement.dataset.ownFrame = "";
  const frame = document.body.appendChild(document.createElement("div"));
  createRoot(frame).render(<WindowControls />);
}

const root = createRoot(document.getElementById("root") as HTMLElement);

connect()
  .then((client) => {
    if (isBar) {
      client.connect();
      root.render(<VoiceBar client={client} />);
      return;
    }
    attachClient(client);
    attachConversationPersistence(client);
    client.connect();
    root.render(
      <StrictMode>
        <ClientProvider client={client}>
          <App />
        </ClientProvider>
      </StrictMode>,
    );
  })
  .catch((error: unknown) => {
    root.render(
      <div className="empty" role="alert">
        <h2>{copy.startFailed}</h2>
        <p>{String(error)}</p>
        <button type="button" className="primary" onClick={() => location.reload()}>
          {copy.retry}
        </button>
      </div>,
    );
  });
