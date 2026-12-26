//! Voice control: Vatra listens, chooses what to press and presses it. Hearing always happens on this computer;
//! deciding does too, with the decision model, or an online AI of the person does it. It runs only between "turn on"
//! and "turn off", and keeps no sound and no record of what was said.

mod brain;
#[cfg(windows)]
mod session;
mod setup;
mod texts;

use std::path::PathBuf;
use std::sync::{Arc, Mutex, PoisonError};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::models::download::Downloader;
use crate::setup::{failed, parse};
use setup::Folder;

const AGENT_SETTING: &str = "voice.agent";
/// The model picked for voice control, when it isn't the one the AI uses in conversations.
const MODEL_SETTING: &str = "voice.model";
/// The choice that means "on this computer".
const LOCAL: &str = "local";
/// Fast, and a cent pays for more than a hundred commands. Offered for an OpenRouter account.
const RECOMMENDED: (&str, &str) = ("https://openrouter.ai/", "deepseek/deepseek-v4.1-flash-1214");

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Phase {
    #[default]
    Off,
    Installing,
    Starting,
    On,
}

#[derive(Default)]
struct State {
    phase: Phase,
    /// Where the running session gets its events. Dropping it ends the session.
    #[cfg(windows)]
    session: Option<tokio::sync::mpsc::UnboundedSender<session::Event>>,
    #[cfg(windows)]
    live: session::Live,
}

pub struct VoiceControl {
    folder: Folder,
    downloader: Downloader,
    state: Mutex<State>,
}

impl VoiceControl {
    pub fn new(folder: PathBuf) -> VoiceControl {
        VoiceControl { folder: Folder(folder), downloader: Downloader::default(), state: Mutex::default() }
    }

    /// Next to the downloaded models: large, and nothing that should follow the person to another computer.
    pub fn default_folder() -> PathBuf {
        crate::default_models_dir().with_file_name("voice")
    }

    fn state(&self) -> std::sync::MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn phase(&self) -> Phase {
        self.state().phase
    }

    fn move_to(&self, from: Phase, to: Phase) -> bool {
        let mut state = self.state();
        let moved = state.phase == from;
        if moved {
            state.phase = to;
        }
        moved
    }
}

fn notify(service: &crate::Service, method: &'static str, params: Value) {
    service.notify(crate::Notification::Models { method, params });
}

fn announce(service: &crate::Service) {
    notify(service, "voice_state", json!({ "phase": service.voice().phase() }));
}

/// The online AIs that can decide. Claude Code, Codex and Copilot run through their own programs, which takes too long.
fn online(service: &crate::Service) -> Vec<Value> {
    let models = service.agents().configured_models().into_iter().filter(|model| model.driver != "copilot");
    models
        .map(|model| {
            let suggested = model.base_url.as_deref().is_some_and(|url| url.starts_with(RECOMMENDED.0)).then_some(RECOMMENDED.1);
            json!({ "agent": model.name, "model": model.model, "suggested": suggested })
        })
        .collect()
}

async fn status(service: &crate::Service) -> Value {
    let voice = service.voice();
    let installed = voice.folder.installed();
    let possible = match service.agents().models() {
        Some(models) => setup::local_possible(&models.hardware().await),
        None => false,
    };
    let setting = |name: &str| service.store().app_setting(name).ok().flatten();
    json!({
        "supported": cfg!(windows),
        "installed": installed.is_some(),
        "local": { "possible": possible, "installed": installed.is_some_and(|installed| installed.local) },
        "sizes": { "local": Folder::size(true), "online": Folder::size(false) },
        "phase": voice.phase(),
        "choices": online(service),
        "agent": setting(AGENT_SETTING),
        "model": setting(MODEL_SETTING),
    })
}

#[derive(Deserialize)]
struct Install {
    #[serde(default)]
    consent: bool,
    #[serde(default)]
    local: bool,
}

#[derive(Deserialize)]
struct Start {
    agent: String,
    /// Another model of the same service, reached with the same key.
    model: Option<String>,
    /// Off for typed commands only.
    #[serde(default = "yes")]
    microphone: bool,
}

fn yes() -> bool {
    true
}

#[derive(Deserialize)]
struct Agent {
    agent: String,
}

/// A model name as the person typed it, or None to keep the AI's own.
fn picked_model(agent: &str, model: Option<String>) -> Result<Option<String>, String> {
    let model = model.map(|model| model.trim().to_string()).filter(|model| !model.is_empty());
    match model {
        _ if agent == LOCAL => Ok(None),
        Some(model) if model.len() > 200 || model.contains(char::is_whitespace) => Err("A model name has no spaces.".into()),
        model => Ok(model),
    }
}

/// Who writes a letter or a poem that doesn't exist yet. What is said to a local voice control stays local.
#[cfg(windows)]
fn writing_agent(service: &crate::Service, agent: &str) -> Option<String> {
    if agent != LOCAL {
        return Some(agent.into());
    }
    service.agents().models().and_then(|models| models.agent_names().into_iter().next())
}

#[cfg(windows)]
async fn start(service: &Arc<crate::Service>, agent: &str, model: Option<String>, microphone: bool) -> Result<(), String> {
    let voice = service.voice();
    let decider = if agent == LOCAL {
        // A conversation's model on the graphics card would leave no room.
        if let Some(models) = service.agents().models() {
            let _ = models.stop().await;
        }
        brain::Decider::Local
    } else {
        brain::Decider::Online { service: Arc::downgrade(service), agent: agent.into(), model }
    };
    let brain = brain::Brain::start(&voice.folder, decider).await?;
    let (sender, inbox) = tokio::sync::mpsc::unbounded_channel();
    let weak = Arc::downgrade(service);
    let show = Arc::new(move |live: &session::Live| {
        if let Some(service) = weak.upgrade() {
            service.voice().state().live = live.clone();
            notify(&service, "voice_live", json!(live));
        }
    });
    let weak = Arc::downgrade(service);
    let loud = move |level: f32| {
        if let Some(service) = weak.upgrade() {
            notify(&service, "voice_level", json!({ "level": level }));
        }
    };
    let writer = session::Writer { service: Arc::downgrade(service), agent: writing_agent(service, agent) };
    let ended = session::run(brain, writer, sender.clone(), inbox, show, loud, microphone).await?;
    {
        let mut state = voice.state();
        state.session = Some(sender);
        state.phase = Phase::On;
    }
    let weak = Arc::downgrade(service);
    tokio::spawn(async move {
        let _ = ended.await;
        if let Some(service) = weak.upgrade() {
            *service.voice().state() = State::default();
            announce(&service);
        }
    });
    Ok(())
}

#[cfg(not(windows))]
async fn start(_: &Arc<crate::Service>, _: &str, _: Option<String>, _: bool) -> Result<(), String> {
    Err("Voice control works only on Windows for now.".into())
}

/// `voice.say`, `voice.answer`, `voice.microphone` and `voice.halt`: what the bar sends.
#[cfg(windows)]
fn tell(service: &crate::Service, method: &str, params: &Value) -> Result<Value, (i64, String)> {
    let event = match method {
        "voice.say" => session::Event::Text(params["text"].as_str().unwrap_or_default().chars().take(500).collect()),
        "voice.answer" => session::Event::Answer(params["yes"] == true),
        "voice.microphone" => session::Event::Microphone(params["on"] == true),
        _ => session::Event::Halt,
    };
    let session = service.voice().state().session.clone();
    session.ok_or_else(|| failed("Voice control is off."))?.send(event).map_err(|_| failed("Voice control is off."))?;
    Ok(json!({}))
}

/// Every `voice.*` request.
pub(crate) async fn handle(service: &Arc<crate::Service>, method: &str, params: Value) -> Result<Value, (i64, String)> {
    let voice = service.voice();
    if !cfg!(windows) && method != "voice.status" {
        return Err(failed("Voice control works only on Windows for now."));
    }
    match method {
        "voice.status" => {}
        #[cfg(windows)]
        "voice.live" => return Ok(json!(voice.state().live)),
        #[cfg(windows)]
        "voice.say" | "voice.answer" | "voice.microphone" | "voice.halt" => return tell(service, method, &params),
        "voice.models" => {
            let agent = parse::<Agent>(params)?.agent;
            return Ok(json!(service.agents().voice_models(&agent).await.map_err(failed)?));
        }
        "voice.install" => {
            let Install { consent, local } = parse(params)?;
            if !consent {
                return Err((-32602, "Setting up voice control needs the person's agreement.".into()));
            }
            if !voice.move_to(Phase::Off, Phase::Installing) {
                return Err(failed("Voice control is busy. Try again in a moment."));
            }
            announce(service);
            // On its own task: a window that closes halfway leaves neither a half setup nor a stuck state.
            let owner = Arc::clone(service);
            let result = tokio::spawn(async move {
                let voice = owner.voice();
                let result = voice.folder.install(local, &voice.downloader, &|progress| notify(&owner, "voice_progress", json!(progress))).await;
                if result.is_ok() {
                    // What an earlier version of voice control left behind.
                    let _ = std::fs::remove_dir_all(crate::default_models_dir().with_file_name("voice-control"));
                }
                voice.move_to(Phase::Installing, Phase::Off);
                announce(&owner);
                result
            })
            .await;
            result.map_err(failed)?.map_err(failed)?;
        }
        "voice.cancel" => voice.downloader.cancel(),
        "voice.start" => {
            let Start { agent, model, microphone } = parse(params)?;
            let picked = picked_model(&agent, model).map_err(failed)?;
            if voice.folder.installed().is_none() {
                return Err(failed("Voice control isn't set up yet."));
            }
            if !voice.move_to(Phase::Off, Phase::Starting) {
                return Err(failed("Voice control is already on or starting."));
            }
            announce(service);
            let result = start(service, &agent, picked.clone(), microphone).await;
            voice.move_to(Phase::Starting, Phase::Off);
            announce(service);
            result.map_err(failed)?;
            service.store().set_app_setting(AGENT_SETTING, Some(&agent)).map_err(failed)?;
            service.store().set_app_setting(MODEL_SETTING, picked.as_deref()).map_err(failed)?;
        }
        "voice.stop" => {
            #[cfg(windows)]
            voice.state().session.take();
            // The models leave the memory before the button says "off".
            for _ in 0..50 {
                if voice.phase() != Phase::On {
                    break;
                }
                tokio::time::sleep(std::time::Duration::from_millis(100)).await;
            }
        }
        "voice.remove" => {
            if voice.phase() != Phase::Off {
                return Err(failed("Turn voice control off first."));
            }
            let folder = voice.folder.0.clone();
            tokio::task::spawn_blocking(move || match std::fs::remove_dir_all(folder) {
                Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(error),
                _ => Ok(()),
            })
            .await
            .map_err(failed)?
            .map_err(|error| failed(format!("Some files couldn't be deleted: {error}")))?;
        }
        _ => return Err((-32601, format!("unknown method `{method}`"))),
    }
    Ok(status(service).await)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_picked_model_is_for_online_services_only() {
        assert_eq!(picked_model("fast", Some(" big/one ".into())), Ok(Some("big/one".into())));
        assert_eq!(picked_model("fast", Some("  ".into())), Ok(None));
        assert_eq!(picked_model(LOCAL, Some("big/one".into())), Ok(None));
        assert!(picked_model("fast", Some("two words".into())).is_err());
    }
}
