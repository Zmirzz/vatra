//! Voice control: a bar that listens and uses the mouse and keyboard for the person. It is ZeroDive, a separate
//! Python program whose reviewed files are part of this binary (see `zero-dive/README.md`). Nothing is put on the
//! computer before the person agrees, and it runs only between "turn on" and "turn off".

use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::Command;
use tokio::sync::Notify;

use crate::models::server::TurnGuard;
use crate::setup::{failed, parse};

const SETUP_TIMEOUT: Duration = Duration::from_secs(20 * 60);
/// The first start compiles every package, which is slow on an old disk.
const READY_TIMEOUT: Duration = Duration::from_secs(120);
const QUIT_TIMEOUT: Duration = Duration::from_secs(8);
const ALREADY_OPEN: i32 = 3;
const STAMP: &str = "installed.txt";
const LOG: &str = "start.log";
const AGENT_SETTING: &str = "voice.agent";
/// The model picked for voice control, when it isn't the one the AI uses in conversations.
const MODEL_SETTING: &str = "voice.model";

macro_rules! files {
    ($($name:literal),* $(,)?) => { &[$(($name, include_bytes!(concat!("../zero-dive/", $name)) as &[u8])),*] };
}

pub const FILES: &[(&str, &[u8])] = files![
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "requirements.txt",
    "vatra_bar.py",
    "vatra_fixes.py",
    "zerodive/__init__.py",
    "zerodive/__main__.py",
    "zerodive/agent.py",
    "zerodive/allow.py",
    "zerodive/app.py",
    "zerodive/eyes.py",
    "zerodive/hands.py",
    "zerodive/ink.py",
    "zerodive/look.py",
    "zerodive/models.py",
    "zerodive/natural.py",
    "zerodive/overlay.py",
    "zerodive/panel.py",
    "zerodive/runner.py",
    "zerodive/script.py",
    "zerodive/silero_vad_v6.onnx",
    "zerodive/system.py",
    "zerodive/undo.py",
    "zerodive/voice.py",
    "zerodive/watch.py",
    "zerodive/win32.py",
    "zerodive/win_input.py",
    "zerodive/win_reader.py",
    "zerodive/window.py",
    "zerodive/zerodive.ico",
];

/// The AI that decides what to click: an address, a model and its key.
pub struct VoiceModel {
    pub driver: String,
    pub base_url: String,
    pub model: String,
    pub api_key: Option<String>,
    /// Runs on this computer, in the server Vatra started.
    pub local: bool,
    /// Keeps a model on this computer loaded while the bar uses it.
    pub guard: Option<TurnGuard>,
}

/// ZeroDive's name for an address it knows. It then also knows how to make that service answer fast.
const KNOWN: [(&str, &str, &str); 7] = [
    ("api.deepseek.com", "deepseek", "DEEPSEEK_API_KEY"),
    ("openrouter.ai", "openrouter", "OPENROUTER_API_KEY"),
    ("api.openai.com", "openai", "OPENAI_API_KEY"),
    ("generativelanguage.googleapis.com", "gemini", "GEMINI_API_KEY"),
    ("api.moonshot.ai", "moonshot", "MOONSHOT_API_KEY"),
    ("api.fireworks.ai", "fireworks", "FIREWORKS_API_KEY"),
    ("api.groq.com", "groq", "GROQ_API_KEY"),
];

impl VoiceModel {
    /// The line `vatra_bar.py` reads first.
    pub fn handshake(&self) -> Result<Value, String> {
        let host = url::Url::parse(&self.base_url).ok().and_then(|url| url.host_str().map(String::from)).unwrap_or_default();
        if self.driver == "anthropic" {
            // ZeroDive has one fixed address for Anthropic, so a key for another one must never be sent there.
            if host != "api.anthropic.com" {
                return Err("Voice control can't use an Anthropic service at a custom address. Choose another AI.".into());
            }
            return Ok(line("anthropic", &self.model, "ANTHROPIC_API_KEY", self.api_key.as_deref(), None));
        }
        if self.driver != "openai" {
            return Err("Voice control can't use this AI. Choose another one.".into());
        }
        Ok(match KNOWN.iter().find(|(known, ..)| *known == host) {
            Some((_, provider, variable)) => line(provider, &self.model, variable, self.api_key.as_deref(), None),
            None => {
                let mut line = line("custom", &self.model, "ZERODIVE_API_KEY", self.api_key.as_deref(), Some(&self.base_url));
                if self.local {
                    // A small model that thinks first takes many seconds for every click.
                    line["extra"] = json!({ "chat_template_kwargs": { "enable_thinking": false } });
                    // A picture takes a small model about seven seconds, and it seldom reads one right.
                    line["config"]["ZERODIVE_VISION"] = json!("never");
                }
                line
            }
        })
    }
}

fn line(provider: &str, model: &str, variable: &str, key: Option<&str>, address: Option<&str>) -> Value {
    let mut config = serde_json::Map::new();
    config.insert(variable.into(), json!(key.unwrap_or_default()));
    if let Some(address) = address {
        config.insert("ZERODIVE_BASE_URL".into(), json!(address));
    }
    json!({ "model": format!("{provider}:{model}"), "config": config })
}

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
    /// Asks the task that owns the running bar to close it.
    stop: Option<Arc<Notify>>,
}

pub struct VoiceControl {
    folder: PathBuf,
    state: Arc<Mutex<State>>,
}

impl VoiceControl {
    pub fn new(folder: PathBuf) -> VoiceControl {
        VoiceControl { folder, state: Arc::default() }
    }

    /// Next to the downloaded models: large, and nothing that should follow the person to another computer.
    pub fn default_folder() -> PathBuf {
        crate::default_models_dir().with_file_name("voice-control")
    }

    fn python(&self) -> PathBuf {
        self.folder.join(".venv").join("Scripts").join("pythonw.exe")
    }

    /// Set up, and with the files of this version of Vatra.
    pub fn installed(&self) -> bool {
        self.python().is_file() && std::fs::read_to_string(self.folder.join(STAMP)).is_ok_and(|stamp| stamp == version())
    }

    pub fn phase(&self) -> Phase {
        self.state.lock().unwrap_or_else(PoisonError::into_inner).phase
    }

    fn move_to(&self, from: Phase, to: Phase) -> bool {
        let mut state = self.state.lock().unwrap_or_else(PoisonError::into_inner);
        let moved = state.phase == from;
        if moved {
            state.phase = to;
        }
        moved
    }
}

/// Changes whenever a shipped file does.
fn version() -> String {
    let mut hash = Sha256::new();
    for (name, bytes) in FILES {
        hash.update(name.as_bytes());
        hash.update(bytes);
    }
    hash.finalize().iter().map(|byte| format!("{byte:02x}")).collect()
}

pub fn write_files(folder: &Path) -> std::io::Result<()> {
    for (name, bytes) in FILES {
        let file = folder.join(name);
        std::fs::create_dir_all(file.parent().unwrap_or(folder))?;
        std::fs::write(file, bytes)?;
    }
    Ok(())
}

fn find_uv() -> Option<PathBuf> {
    let home = std::env::var_os("USERPROFILE").map(|home| PathBuf::from(home).join(".local").join("bin"));
    std::env::split_paths(&crate::deps::fresh_path()).chain(home).map(|dir| dir.join("uv.exe")).find(|file| file.is_file())
}

/// Its own Python and packages, all in `folder`. Only ready-made packages with the hash Vatra was built with are
/// taken, so no install script runs.
async fn install(voice: &VoiceControl, progress: &(dyn Fn(String) + Send + Sync)) -> Result<(), String> {
    let explain = |error: crate::deps::DepError| match error {
        crate::deps::DepError::Failed { tail, .. } => {
            format!("The download didn't finish. Check your internet connection and try again.\n{}", tail.join("\n"))
        }
        other => other.to_string(),
    };
    let uv = match find_uv() {
        Some(uv) => uv,
        None => {
            let winget = crate::deps::find_winget().ok_or_else(|| crate::deps::DepError::NoWinget.to_string())?;
            crate::deps::install(&winget, "astral-sh.uv", crate::deps::INSTALL_TIMEOUT, progress).await.map_err(explain)?;
            crate::deps::apply_fresh_path();
            find_uv().ok_or("uv was installed but couldn't be found. Restart Vatra and try again.")?
        }
    };
    let folder = &voice.folder;
    let _ = std::fs::remove_file(folder.join(STAMP));
    write_files(folder).map_err(|error| error.to_string())?;
    let run = |args: &[&str]| {
        let mut command = Command::new(&uv);
        command.args(args).arg("--no-config").current_dir(folder);
        crate::deps::supervise(command, SETUP_TIMEOUT, progress)
    };
    run(&["venv", ".venv", "--clear", "--managed-python", "--python", "3.13"]).await.map_err(explain)?;
    run(&["pip", "sync", "requirements.txt", "--python", ".venv", "--require-hashes", "--only-binary", ":all:"]).await.map_err(explain)?;
    progress("Getting the speech model (480 MB)".into());
    let mut speech = Command::new(folder.join(".venv").join("Scripts").join("python.exe"));
    speech.args(["-s", "vatra_fixes.py"]).current_dir(folder).env_remove("PYTHONPATH").env_remove("PYTHONHOME");
    crate::deps::supervise(speech, SETUP_TIMEOUT, progress).await.map_err(explain)?;
    // The small one that an earlier version of Vatra used.
    let _ = std::fs::remove_dir_all(folder.join("speech_model"));
    std::fs::write(folder.join(STAMP), version()).map_err(|error| error.to_string())
}

/// Starts the bar and waits until it is on the screen. A task keeps it until the person closes it, here or on the bar.
async fn start(service: &Arc<crate::Service>, model: VoiceModel) -> Result<(), String> {
    let voice = service.voice();
    let mut hello = model.handshake()?.to_string();
    hello.push('\n');
    let log = std::fs::File::create(voice.folder.join(LOG)).map_err(|error| error.to_string())?;
    let mut command = Command::new(voice.python());
    // Not in a process group: ending one would also close the programs the bar opened for the person.
    command
        .args(["-s", "vatra_bar.py"])
        .current_dir(&voice.folder)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(log))
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME");
    let mut child = command.spawn().map_err(|error| error.to_string())?;
    let mut input = child.stdin.take().ok_or("no input")?;
    let mut output = BufReader::new(child.stdout.take().ok_or("no output")?).lines();
    let greeting = async {
        input.write_all(hello.as_bytes()).await.ok()?;
        input.flush().await.ok()?;
        loop {
            match output.next_line().await {
                Ok(Some(line)) if line.trim() == "ready" => return Some(()),
                Ok(Some(_)) => {}
                _ => return None,
            }
        }
    };
    if !matches!(tokio::time::timeout(READY_TIMEOUT, greeting).await, Ok(Some(()))) {
        drop(input);
        let code = tokio::time::timeout(Duration::from_secs(2), child.wait()).await.ok().and_then(Result::ok).and_then(|exit| exit.code());
        let _ = child.kill().await;
        if code == Some(ALREADY_OPEN) {
            return Err("ZeroDive is already open on this computer. Close it first, then turn voice control on here.".into());
        }
        let log = std::fs::read_to_string(voice.folder.join(LOG)).unwrap_or_default();
        let last = log.lines().rfind(|line| !line.trim().is_empty()).unwrap_or("It gave no reason.");
        return Err(format!("Voice control couldn't start. {last}"));
    }
    let stop = Arc::new(Notify::new());
    {
        let mut state = voice.state.lock().unwrap_or_else(PoisonError::into_inner);
        state.phase = Phase::On;
        state.stop = Some(Arc::clone(&stop));
    }
    let state = Arc::clone(&voice.state);
    let service = Arc::downgrade(service);
    tokio::spawn(async move {
        let _guard = model.guard;
        // What it still prints is read and dropped, so a full pipe never blocks it.
        let drain = tokio::spawn(async move { while let Ok(Some(_)) = output.next_line().await {} });
        let closed = tokio::select! {
            _ = child.wait() => true,
            () = stop.notified() => false,
        };
        drop(input);
        if !closed && tokio::time::timeout(QUIT_TIMEOUT, child.wait()).await.is_err() {
            let _ = child.kill().await;
        }
        drain.abort();
        *state.lock().unwrap_or_else(PoisonError::into_inner) = State::default();
        if let Some(service) = service.upgrade() {
            announce(&service);
        }
    });
    Ok(())
}

fn announce(service: &crate::Service) {
    service.notify(crate::Notification::Models { method: "voice_state", params: json!({ "phase": service.voice().phase() }) });
}

/// The model ZeroDive was built and tested with: fast, and a cent pays for more than a hundred commands. It is offered
/// for an OpenRouter account whose own model may be anything.
const RECOMMENDED: (&str, &str) = ("https://openrouter.ai/", "deepseek/deepseek-v4.1-flash-1214");

/// The AIs that can drive the bar. Claude Code, Codex and Copilot run through their own programs, which it can't use.
fn choices(service: &crate::Service) -> Vec<Value> {
    let agents = service.agents();
    let mut found: Vec<Value> = agents
        .configured_models()
        .into_iter()
        .filter(|model| {
            let probe = VoiceModel {
                driver: model.driver.clone(),
                base_url: model.base_url.clone().unwrap_or_else(|| vatra_engine::model::DEFAULT_BASE_URL.into()),
                model: model.model.clone(),
                api_key: None,
                local: false,
                guard: None,
            };
            probe.handshake().is_ok()
        })
        .map(|model| {
            let suggested = model.base_url.as_deref().is_some_and(|url| url.starts_with(RECOMMENDED.0)).then_some(RECOMMENDED.1);
            json!({ "agent": model.name, "model": model.model, "local": false, "suggested": suggested })
        })
        .collect();
    if let Some(models) = agents.models() {
        found.extend(models.agent_names().into_iter().map(|name| {
            let model = name.trim_start_matches(crate::models::AGENT_PREFIX).to_string();
            json!({ "agent": name, "model": model, "local": true })
        }));
    }
    found
}

fn status(service: &crate::Service) -> Value {
    let voice = service.voice();
    json!({
        "supported": cfg!(windows),
        "installed": voice.installed(),
        "phase": voice.phase(),
        "choices": choices(service),
        "agent": service.store().app_setting(AGENT_SETTING).ok().flatten(),
        "model": service.store().app_setting(MODEL_SETTING).ok().flatten(),
    })
}

#[derive(Deserialize)]
struct Consent {
    #[serde(default)]
    consent: bool,
}

#[derive(Deserialize)]
struct Start {
    agent: String,
    /// Another model of the same service, reached with the same key.
    model: Option<String>,
}

#[derive(Deserialize)]
struct Agent {
    agent: String,
}

/// A model name as the person typed it, or None to keep the AI's own.
fn picked_model(agent: &str, model: Option<String>) -> Result<Option<String>, String> {
    let model = model.map(|model| model.trim().to_string()).filter(|model| !model.is_empty());
    if agent.starts_with(crate::models::AGENT_PREFIX) {
        return Ok(None);
    }
    match model {
        Some(model) if model.len() > 200 || model.contains(char::is_whitespace) => Err("A model name has no spaces.".into()),
        model => Ok(model),
    }
}

/// What the service behind an AI offers, asked with the person's own key and only at that key's own address.
async fn offered(model: &VoiceModel) -> Result<Vec<String>, String> {
    model.handshake()?;
    let client = reqwest::Client::new();
    let key = model.api_key.as_deref().unwrap_or_default();
    let base = model.base_url.trim_end_matches('/');
    let request = if model.driver == "anthropic" {
        client
            .get(format!("{}/v1/models?limit=1000", base.trim_end_matches("/v1")))
            .header("x-api-key", key)
            .header("anthropic-version", "2023-06-01")
    } else if key.is_empty() {
        client.get(format!("{base}/models"))
    } else {
        client.get(format!("{base}/models")).bearer_auth(key)
    };
    let body: Value = async { request.timeout(Duration::from_secs(20)).send().await?.error_for_status()?.json().await }
        .await
        .map_err(|error: reqwest::Error| error.without_url().to_string())?;
    let mut names: Vec<String> = body["data"].as_array().into_iter().flatten().filter_map(|row| row["id"].as_str()).map(String::from).collect();
    names.sort();
    Ok(names)
}

/// `voice.status`, `voice.models`, `voice.suggest`, `voice.install`, `voice.start`, `voice.stop` and `voice.remove`.
pub(crate) async fn handle(service: &Arc<crate::Service>, method: &str, params: Value) -> Result<Value, (i64, String)> {
    let voice = service.voice();
    if !cfg!(windows) && method != "voice.status" {
        return Err(failed("Voice control works only on Windows for now."));
    }
    match method {
        "voice.status" => {}
        "voice.suggest" => {
            let models = service.models().map_err(failed)?;
            return Ok(json!(models.suggest_voice().await));
        }
        "voice.models" => {
            let agent = parse::<Agent>(params)?.agent;
            if agent.starts_with(crate::models::AGENT_PREFIX) {
                return Ok(json!([])); // Asking would load the model.
            }
            let model = service.agents().voice_model(&agent).await.map_err(failed)?;
            return Ok(json!(offered(&model).await.map_err(failed)?));
        }
        "voice.install" => {
            if !parse::<Consent>(params)?.consent {
                return Err((-32602, "Setting up voice control needs the person's agreement.".into()));
            }
            if !voice.move_to(Phase::Off, Phase::Installing) {
                return Err(failed("Voice control is busy. Try again in a moment."));
            }
            announce(service);
            // On its own task: a window that closes halfway leaves neither a half setup nor a stuck state.
            let owner = Arc::clone(service);
            let result = tokio::spawn(async move {
                let result = install(owner.voice(), &|line| {
                    owner.notify(crate::Notification::Models { method: "voice_progress", params: json!({ "line": line }) })
                })
                .await;
                owner.voice().move_to(Phase::Installing, Phase::Off);
                announce(&owner);
                result
            })
            .await;
            result.map_err(failed)?.map_err(failed)?;
        }
        "voice.start" => {
            let Start { agent, model } = parse(params)?;
            let picked = picked_model(&agent, model).map_err(failed)?;
            if !voice.installed() {
                return Err(failed("Voice control isn't set up yet."));
            }
            if !voice.move_to(Phase::Off, Phase::Starting) {
                return Err(failed("Voice control is already on or starting."));
            }
            announce(service);
            let result = match service.agents().voice_model(&agent).await {
                Ok(mut model) => {
                    if let Some(picked) = &picked {
                        model.model.clone_from(picked);
                    }
                    start(service, model).await
                }
                Err(error) => Err(error),
            };
            voice.move_to(Phase::Starting, Phase::Off);
            announce(service);
            result.map_err(failed)?;
            service.store().set_app_setting(AGENT_SETTING, Some(&agent)).map_err(failed)?;
            service.store().set_app_setting(MODEL_SETTING, picked.as_deref()).map_err(failed)?;
        }
        "voice.stop" => {
            let stop = voice.state.lock().unwrap_or_else(PoisonError::into_inner).stop.clone();
            if let Some(stop) = stop {
                stop.notify_one();
            }
        }
        "voice.remove" => {
            if voice.phase() != Phase::Off {
                return Err(failed("Turn voice control off first."));
            }
            let folder = voice.folder.clone();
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
    Ok(status(service))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn model(driver: &str, base_url: &str) -> VoiceModel {
        VoiceModel { driver: driver.into(), base_url: base_url.into(), model: "m".into(), api_key: Some("k".into()), local: false, guard: None }
    }

    #[test]
    fn a_known_service_keeps_its_name_and_any_other_goes_by_its_address() {
        let known = model("openai", "https://openrouter.ai/api/v1").handshake().unwrap();
        assert_eq!(known, json!({ "model": "openrouter:m", "config": { "OPENROUTER_API_KEY": "k" } }));
        let own = model("openai", "http://127.0.0.1:9000/v1").handshake().unwrap();
        assert_eq!(own["model"], "custom:m");
        assert_eq!(own["config"], json!({ "ZERODIVE_API_KEY": "k", "ZERODIVE_BASE_URL": "http://127.0.0.1:9000/v1" }));
        assert!(own.get("extra").is_none());
        let mut here = model("openai", "http://127.0.0.1:9000/v1");
        here.local = true;
        assert_eq!(here.handshake().unwrap()["extra"]["chat_template_kwargs"]["enable_thinking"], false);
        assert_eq!(here.handshake().unwrap()["config"]["ZERODIVE_VISION"], "never");
    }

    #[test]
    fn a_key_is_never_sent_to_another_address_than_its_own() {
        assert!(model("anthropic", "https://proxy.example/v1").handshake().is_err());
        assert_eq!(model("openai", "https://openrouter.ai.example/v1").handshake().unwrap()["model"], "custom:m");
        assert!(model("copilot", "https://api.githubcopilot.com").handshake().is_err());
    }

    #[test]
    fn a_picked_model_is_for_services_only() {
        assert_eq!(picked_model("fast", Some(" big/one ".into())), Ok(Some("big/one".into())));
        assert_eq!(picked_model("fast", Some("  ".into())), Ok(None));
        assert_eq!(picked_model("local:gemma", Some("big/one".into())), Ok(None));
        assert!(picked_model("fast", Some("two words".into())).is_err());
    }

    #[tokio::test]
    async fn the_models_of_a_service_are_asked_with_its_key() {
        use wiremock::{Mock, MockServer, ResponseTemplate, matchers};
        let server = MockServer::start().await;
        Mock::given(matchers::path("/v1/models"))
            .and(matchers::header("authorization", "Bearer k"))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({ "data": [{ "id": "b" }, { "id": "a" }] })))
            .mount(&server)
            .await;
        assert_eq!(offered(&model("openai", &format!("{}/v1", server.uri()))).await.unwrap(), ["a", "b"]);
    }

    #[test]
    fn every_source_file_is_shipped() {
        let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("zero-dive/zerodive");
        for entry in std::fs::read_dir(folder).unwrap() {
            let name = entry.unwrap().file_name().to_string_lossy().into_owned();
            if name != "__pycache__" {
                assert!(FILES.iter().any(|(file, _)| *file == format!("zerodive/{name}")), "{name} is missing from FILES");
            }
        }
    }

    #[test]
    fn files_alone_do_not_count_as_set_up() {
        let folder = tempfile::tempdir().unwrap();
        let voice = VoiceControl::new(folder.path().into());
        write_files(folder.path()).unwrap();
        assert!(!voice.installed());
        std::fs::create_dir_all(voice.python().parent().unwrap()).unwrap();
        std::fs::write(voice.python(), "").unwrap();
        std::fs::write(folder.path().join(STAMP), "an older version").unwrap();
        assert!(!voice.installed());
        std::fs::write(folder.path().join(STAMP), version()).unwrap();
        assert!(voice.installed());
    }
}
