//! How much of each subscription is left, and how much was used each day. Claude Code and Codex are asked directly, as
//! their own usage screens do; other agents answer `/status`. Nothing here runs a model.

use std::sync::Arc;

use serde_json::{Value, json};
use vatra_core::{LimitWindow, Store};

use crate::agents::UsageSource;
use crate::service::Service;

const KEY: &str = "limits.";

/// A reading this fresh is not asked for again: several parts of the app may want it at the same moment.
const FRESH_SECS: i64 = 30;
pub const HISTORY_DAYS: i64 = 30;
const ALLOWED: &str = "usage.claude_logs";

fn save(store: &Store, provider: &str, windows: Vec<Value>, plan: Option<&str>, asked: bool) {
    let value = json!({"at": crate::scheduler::now(), "windows": windows, "plan": plan, "asked": asked});
    let _ = store.set_app_setting(&format!("{KEY}{provider}"), Some(&value.to_string()));
}

fn read(store: &Store, provider: &str) -> Option<Value> {
    store.app_setting(&format!("{KEY}{provider}")).ok().flatten().and_then(|raw| serde_json::from_str(&raw).ok())
}

/// Keeps what Claude said at the end of a turn. Called for every rate-limit report. A report names only some of the
/// windows, so the others stay as they were.
pub fn record_claude(store: &Store, windows: &[LimitWindow]) {
    if windows.is_empty() {
        return;
    }
    let old = read(store, "claude").unwrap_or_default();
    let mut kept: Vec<Value> = old["windows"].as_array().cloned().unwrap_or_default();
    for new in windows {
        let value = json!({"key": new.name, "left": (1.0 - new.used).clamp(0.0, 1.0), "resets_at": new.resets_at});
        match kept.iter_mut().find(|window| window["key"] == new.name.as_str()) {
            Some(window) => *window = value,
            None => kept.push(value),
        }
    }
    kept.sort_by_key(|window| match window["key"].as_str() {
        Some("five_hour") => 0,
        Some("seven_day") => 1,
        _ => 2,
    });
    save(store, "claude", kept, old["plan"].as_str(), false);
}

/// Reads the limit lines of Codex's `/status`, like `**codex 5h limit:** 99% left (resets 23:29)`.
pub fn parse_status(text: &str) -> Vec<Value> {
    text.lines()
        .filter_map(|line| {
            let rest = line.trim().strip_prefix("**")?;
            let (label, after) = rest.split_once(":**")?;
            let after = after.trim();
            let percent: f64 = after.split_once("% left")?.0.trim().parse().ok()?;
            let resets = after.split_once("(resets ").and_then(|(_, tail)| tail.split_once(')')).map(|(when, _)| when.trim().to_string());
            let label = label.strip_prefix("codex ").unwrap_or(label);
            Some(json!({"key": label, "left": (percent / 100.0).clamp(0.0, 1.0), "resets_text": resets}))
        })
        .collect()
}

/// The accounts behind the person's agents, each once: its id, its name, an agent that uses it and how it is read.
fn accounts(service: &Arc<Service>) -> Vec<(&'static str, &'static str, String, UsageSource)> {
    let agents = service.agents();
    let mut found: Vec<(&'static str, &'static str, String, UsageSource)> = Vec::new();
    for agent in agents.names() {
        let Some(source) = agents.usage_source(&agent) else { continue };
        let (id, name) = match &source {
            UsageSource::Claude(_) => ("claude", "Claude"),
            UsageSource::Codex(_) | UsageSource::Status("codex") => ("codex", "ChatGPT"),
            UsageSource::Status(_) => ("antigravity", "Antigravity"),
        };
        if !found.iter().any(|(seen, ..)| *seen == id) {
            found.push((id, name, agent, source));
        }
    }
    found.sort_by_key(|(id, ..)| ["claude", "codex", "antigravity"].iter().position(|known| known == id));
    found
}

pub fn get(service: &Arc<Service>) -> Value {
    let providers: Vec<Value> = accounts(service)
        .into_iter()
        .map(|(id, name, ..)| {
            let stored = read(service.store(), id).unwrap_or_default();
            json!({
                "id": id, "name": name, "refreshable": true, "updated": stored["at"], "plan": stored["plan"],
                "windows": stored["windows"].as_array().cloned().unwrap_or_default(),
            })
        })
        .collect();
    json!({"providers": providers})
}

async fn refresh(service: &Arc<Service>, provider: &str) -> Result<Value, String> {
    static ONE_AT_A_TIME: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
    let (_, _, agent, source) = accounts(service).into_iter().find(|(id, ..)| *id == provider).ok_or_else(|| "That agent isn't set up.".to_string())?;
    let _turn = ONE_AT_A_TIME.lock().await;
    let store = service.store();
    if read(store, provider).is_some_and(|old| old["asked"] == true && crate::scheduler::now() - old["at"].as_i64().unwrap_or(0) < FRESH_SECS) {
        return Ok(get(service));
    }
    let hidden = service.agents().private_env();
    let (windows, plan) = match &source {
        UsageSource::Claude(binary) => {
            let answer = vatra_claude::probe_usage(binary, &hidden).await?;
            (crate::usage::claude_windows(&answer), answer["subscription_type"].as_str().map(String::from))
        }
        UsageSource::Codex(binary) => {
            let account = crate::usage::codex_account(binary, &hidden).await?;
            if let Some(days) = account.days {
                let _ = store.set_app_setting("usage.codex_days", Some(&json!(days).to_string()));
            }
            (account.windows, account.plan)
        }
        UsageSource::Status(_) => (parse_status(&service.agents().agent_command(&agent, "/status").await?), None),
    };
    if windows.is_empty() {
        return Err("This agent didn't report its limits.".to_string());
    }
    save(store, provider, windows, plan.as_deref(), true);
    Ok(get(service))
}

/// Tokens for each day. Codex counts for the whole account; Claude is counted from the logs on this computer, once the
/// person has said yes.
async fn history(service: &Arc<Service>, offset_min: i64) -> Value {
    let store = service.store();
    let accounts = accounts(service);
    let has = |id: &str| accounts.iter().any(|(known, ..)| *known == id);
    let allowed = store.app_setting(ALLOWED).ok().flatten().as_deref() == Some("true");
    let mut found = Vec::new();
    if has("claude") {
        let folder = service.source_dirs().claude.clone();
        let now = crate::scheduler::now();
        let days = if allowed { tokio::task::spawn_blocking(move || crate::usage::claude_days(&folder, HISTORY_DAYS, offset_min, now)).await.ok() } else { None };
        found.push(json!({"id": "claude", "name": "Claude", "allowed": allowed, "days": days}));
    }
    if accounts.iter().any(|(id, _, _, source)| *id == "codex" && matches!(source, UsageSource::Codex(_))) {
        let days: Option<Value> = store.app_setting("usage.codex_days").ok().flatten().and_then(|raw| serde_json::from_str(&raw).ok());
        found.push(json!({"id": "codex", "name": "ChatGPT", "allowed": true, "days": days}));
    }
    json!({"length": HISTORY_DAYS, "providers": found})
}

pub async fn handle(service: &Arc<Service>, method: &str, params: Value) -> Result<Value, (i64, String)> {
    match method {
        "limits.get" => Ok(get(service)),
        "limits.refresh" => {
            let provider = params["provider"].as_str().unwrap_or_default().to_string();
            refresh(service, &provider).await.map_err(|message| (-32602, message))
        }
        "limits.history" => Ok(history(service, params["tz_offset_min"].as_i64().unwrap_or(0).clamp(-14 * 60, 14 * 60)).await),
        "limits.allow_history" => {
            let allowed = params["allowed"].as_bool().ok_or((-32602, "`allowed` is missing".to_string()))?;
            service.store().set_app_setting(ALLOWED, Some(if allowed { "true" } else { "false" })).map_err(|error| (-32000, error.to_string()))?;
            Ok(json!({}))
        }
        _ => Err((-32601, format!("unknown method `{method}`"))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn limit_lines_of_status_are_read() {
        let text = "**Model:** gpt\n**codex 5h limit:** 99% left (resets 23:29)  \n**codex Weekly limit:** 21% left (resets 20:43 on 12 nov.)\n**codex Credits:** 0\n**Limits:** data not available yet";
        let found = parse_status(text);
        assert_eq!(found.len(), 2);
        assert_eq!(found[0]["key"], "5h limit");
        assert_eq!(found[1]["resets_text"], "20:43 on 12 nov.");
        assert!((found[1]["left"].as_f64().unwrap() - 0.21).abs() < 1e-9);
    }

    #[test]
    fn a_report_during_a_turn_keeps_the_windows_it_does_not_name() {
        let store = Store::open_in_memory().unwrap();
        save(&store, "claude", vec![json!({"key": "five_hour", "left": 0.9}), json!({"key": "model:Opus", "left": 0.5})], Some("pro"), true);
        record_claude(&store, &[LimitWindow { name: "five_hour".into(), used: 0.4, resets_at: Some(9) }]);
        let now = read(&store, "claude").unwrap();
        assert_eq!(now["plan"], "pro");
        assert_eq!(now["windows"].as_array().unwrap().len(), 2);
        assert!((now["windows"][0]["left"].as_f64().unwrap() - 0.6).abs() < 1e-9);
        assert_eq!(now["windows"][1]["key"], "model:Opus");
    }
}
