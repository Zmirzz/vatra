//! Real numbers about a person's subscriptions, read from the official programs they are signed in to and from Claude
//! Code's own logs. Nothing here sends a message to a model, and only counts ever leave this file.

use std::collections::{BTreeMap, HashMap};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, SystemTime};

use serde_json::{Value, json};
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt};

const DAY_SECS: i64 = 86_400;
const WEEK_MINS: i64 = 7 * 24 * 60;
const MONTH_MINS: i64 = 30 * 24 * 60;
/// Codex loads its plugins before it answers, which takes a while on a busy computer.
const CODEX_TIMEOUT: Duration = Duration::from_secs(60);
const MAX_LINE: u64 = 4 * 1024 * 1024;

fn epoch(value: &Value) -> Option<i64> {
    value.as_i64().or_else(|| chrono::DateTime::parse_from_rfc3339(value.as_str()?).ok().map(|at| at.timestamp()))
}

fn window(key: impl Into<String>, used_percent: f64, resets_at: Option<i64>) -> Value {
    json!({"key": key.into(), "left": (1.0 - used_percent / 100.0).clamp(0.0, 1.0), "resets_at": resets_at})
}

/// The windows in Claude Code's answer to `get_usage`. Its percentages say how much is used, from 0 to 100.
pub fn claude_windows(response: &Value) -> Vec<Value> {
    let limits = &response["rate_limits"];
    let used = |entry: &Value| entry["utilization_precise"].as_f64().or(entry["utilization"].as_f64());
    let mut windows: Vec<Value> = ["five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet"]
        .into_iter()
        .filter_map(|key| Some(window(key, used(&limits[key])?, epoch(&limits[key]["resets_at"]))))
        .collect();
    windows.extend(limits["model_scoped"].as_array().into_iter().flatten().filter_map(|entry| {
        Some(window(format!("model:{}", entry["display_name"].as_str()?), used(entry)?, epoch(&entry["resets_at"])))
    }));
    windows
}

/// The windows in Codex's answer to `account/rateLimits/read`. `primary` and `secondary` are only positions, so the
/// length of each window says what it is.
pub fn codex_windows(response: &Value) -> Vec<Value> {
    let by_id = &response["rateLimitsByLimitId"]["codex"];
    let limits = if by_id.is_object() { by_id } else { &response["rateLimits"] };
    let monthly = matches!(limits["planType"].as_str(), Some("free" | "go"));
    [("primary", if monthly { MONTH_MINS } else { 300 }), ("secondary", WEEK_MINS)]
        .into_iter()
        .filter_map(|(position, usual)| {
            let entry = &limits[position];
            let minutes = entry["windowDurationMins"].as_i64().unwrap_or(usual);
            let key = if minutes >= MONTH_MINS { "month" } else if minutes >= WEEK_MINS { "seven_day" } else { "five_hour" };
            Some(window(key, entry["usedPercent"].as_f64()?, epoch(&entry["resetsAt"])))
        })
        .collect()
}

pub struct CodexAccount {
    pub windows: Vec<Value>,
    pub plan: Option<String>,
    /// Tokens for each day, as the account counts them on every device. Older versions of Codex don't say.
    pub days: Option<BTreeMap<String, u64>>,
}

/// Asks the Codex program the person is signed in to about their account, through its own app server.
pub async fn codex_account(binary: &Path, hidden_env: &[String]) -> Result<CodexAccount, String> {
    let mut command = tokio::process::Command::new(binary);
    command.arg("app-server").stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).kill_on_drop(true);
    for name in hidden_env {
        command.env_remove(name);
    }
    #[cfg(windows)]
    command.creation_flags(0x0800_0000);
    #[cfg(unix)]
    command.process_group(0);
    let tree = vatra_core::ProcessGroup::new().map_err(|error| error.to_string())?;
    let mut child = command.spawn().map_err(|_| "Codex couldn't be started.".to_string())?;
    tree.adopt(&child).map_err(|error| error.to_string())?;
    let answer = tokio::time::timeout(CODEX_TIMEOUT, async {
        let mut input = child.stdin.take().ok_or("Codex has no input")?;
        let mut output = tokio::io::BufReader::new(child.stdout.take().ok_or("Codex has no output")?);
        let first = json!({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "vatra", "title": "Vatra", "version": env!("CARGO_PKG_VERSION")}}});
        input.write_all(format!("{first}\n").as_bytes()).await.map_err(|_| "Codex stopped")?;
        let (mut limits, mut usage) = (None, None);
        while limits.is_none() || usage.is_none() {
            let mut line = String::new();
            let count = (&mut output).take(MAX_LINE).read_line(&mut line).await.map_err(|_| "Codex stopped")?;
            if count == 0 {
                return Err("Codex stopped before it answered.");
            }
            let Ok(message) = serde_json::from_str::<Value>(&line) else { continue };
            match message["id"].as_i64() {
                Some(1) => {
                    for request in [json!({"method": "initialized"}), json!({"id": 2, "method": "account/rateLimits/read", "params": null}), json!({"id": 3, "method": "account/usage/read", "params": null})] {
                        input.write_all(format!("{request}\n").as_bytes()).await.map_err(|_| "Codex stopped")?;
                    }
                }
                Some(2) => limits = Some(message),
                Some(3) => usage = Some(message),
                _ => {}
            }
        }
        Ok((limits.unwrap_or_default(), usage.unwrap_or_default()))
    })
    .await;
    let _ = tree.kill_all();
    let _ = child.start_kill();
    let (limits, usage) = answer.map_err(|_| "Codex took too long to answer.".to_string())?.map_err(String::from)?;
    let limits = &limits["result"];
    let windows = codex_windows(limits);
    if windows.is_empty() {
        return Err("Codex didn't report its limits. Open Codex and check that you're signed in.".into());
    }
    let days = usage["result"]["dailyUsageBuckets"].as_array().map(|buckets| {
        buckets.iter().filter_map(|bucket| Some((bucket["startDate"].as_str()?.to_string(), bucket["tokens"].as_u64()?))).collect()
    });
    Ok(CodexAccount { windows, plan: limits["rateLimits"]["planType"].as_str().map(String::from), days })
}

/// One answer of Claude: which one, when, and how many tokens it took.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Answer {
    id: u64,
    at: i64,
    tokens: u64,
}

fn hash(text: &str) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    text.hash(&mut hasher);
    hasher.finish()
}

fn answer(line: &str) -> Option<Answer> {
    // Most lines are messages and tool results. This check spares parsing them.
    if !line.contains("\"usage\"") || !line.contains("\"assistant\"") {
        return None;
    }
    let value: Value = serde_json::from_str(line).ok()?;
    let usage = value["message"]["usage"].as_object()?;
    let tokens = ["input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"].iter().filter_map(|key| usage.get(*key)?.as_u64()).sum();
    Some(Answer { id: hash(value["message"]["id"].as_str()?), at: epoch(&value["timestamp"])?, tokens })
}

fn read_log(path: &Path) -> Vec<Answer> {
    let Ok(file) = std::fs::File::open(path) else { return Vec::new() };
    let mut found: HashMap<u64, Answer> = HashMap::new();
    let mut reader = BufReader::with_capacity(256 * 1024, file);
    let mut line = Vec::new();
    loop {
        line.clear();
        match reader.read_until(b'\n', &mut line) {
            Ok(0) | Err(_) => break,
            Ok(_) => {}
        }
        // One answer takes several lines, each with the count so far.
        if let Some(new) = std::str::from_utf8(&line).ok().and_then(answer) {
            let kept = found.entry(new.id).or_insert(new);
            kept.tokens = kept.tokens.max(new.tokens);
        }
    }
    found.into_values().collect()
}

type Logs = HashMap<PathBuf, (SystemTime, u64, Vec<Answer>)>;

fn log_files(folder: &Path, depth: u8, since: SystemTime, found: &mut Vec<(PathBuf, SystemTime, u64)>) {
    for entry in std::fs::read_dir(folder).into_iter().flatten().flatten() {
        let Ok(kind) = entry.file_type() else { continue };
        let path = entry.path();
        if kind.is_dir() && depth > 0 {
            log_files(&path, depth - 1, since, found);
        } else if kind.is_file() && path.extension().is_some_and(|extension| extension == "jsonl")
            && let Ok(data) = entry.metadata() && let Ok(changed) = data.modified() && changed >= since
        {
            found.push((path, changed, data.len()));
        }
    }
}

/// Claude's tokens for each local day of the last `days` days, from the logs Claude Code keeps in `claude/projects`.
/// The first count reads every recent log; after that only the ones that changed.
pub fn claude_days(claude: &Path, days: i64, offset_min: i64, now: i64) -> BTreeMap<String, u64> {
    static SEEN: OnceLock<Mutex<Logs>> = OnceLock::new();
    let mut seen = SEEN.get_or_init(Default::default).lock().unwrap_or_else(|broken| broken.into_inner());
    let start = (now + offset_min * 60).div_euclid(DAY_SECS) * DAY_SECS - offset_min * 60 - (days - 1) * DAY_SECS;
    let since = SystemTime::UNIX_EPOCH + Duration::from_secs(start.max(0) as u64);
    let mut files = Vec::new();
    log_files(&claude.join("projects"), 5, since, &mut files);
    seen.retain(|path, _| files.iter().any(|(kept, ..)| kept == path));
    for (path, changed, size) in files {
        if seen.get(&path).is_none_or(|(at, len, _)| *at != changed || *len != size) {
            let answers = read_log(&path);
            seen.insert(path, (changed, size, answers));
        }
    }
    // A continued conversation starts with a copy of the old one, so an answer counts once across all logs.
    let mut answers: HashMap<u64, Answer> = HashMap::new();
    for found in seen.values().flat_map(|(_, _, answers)| answers).filter(|found| found.at >= start) {
        let kept = answers.entry(found.id).or_insert(*found);
        kept.tokens = kept.tokens.max(found.tokens);
        kept.at = kept.at.min(found.at);
    }
    let mut totals = BTreeMap::new();
    for found in answers.values() {
        if let Some(day) = chrono::DateTime::from_timestamp(found.at + offset_min * 60, 0) {
            *totals.entry(day.format("%Y-%m-%d").to_string()).or_insert(0) += found.tokens;
        }
    }
    totals
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn claude_windows_come_from_its_own_answer() {
        let found = claude_windows(&json!({"rate_limits": {
            "five_hour": {"utilization": 42, "utilization_precise": 41.6, "resets_at": "2026-12-25T23:50:00+00:00"},
            "seven_day": {"utilization": 87, "resets_at": null}, "seven_day_opus": null,
            "model_scoped": [{"display_name": "Opus", "utilization": 10, "resets_at": null}, {"display_name": "Unknown", "utilization": null}],
        }}));
        assert_eq!(found.iter().map(|w| w["key"].as_str().unwrap()).collect::<Vec<_>>(), ["five_hour", "seven_day", "model:Opus"]);
        assert!((found[0]["left"].as_f64().unwrap() - 0.584).abs() < 1e-9);
        assert_eq!(found[0]["resets_at"], 1_798_242_600);
    }

    #[test]
    fn codex_windows_are_named_by_their_length() {
        let found = codex_windows(&json!({"rateLimits": {"planType": "plus",
            "primary": {"usedPercent": 99, "windowDurationMins": 300, "resetsAt": 5}, "secondary": {"usedPercent": 79, "windowDurationMins": 10080}}}));
        assert_eq!(found[0]["key"], "five_hour");
        assert_eq!(found[1]["key"], "seven_day");
        assert!((found[1]["left"].as_f64().unwrap() - 0.21).abs() < 1e-9);
        let free = codex_windows(&json!({"rateLimits": {"planType": "free", "primary": {"usedPercent": 5}}}));
        assert_eq!(free[0]["key"], "month");
    }

    #[test]
    fn an_answer_counts_once_on_its_local_day() {
        let dir = tempfile::tempdir().unwrap();
        let project = dir.path().join("projects").join("p");
        std::fs::create_dir_all(&project).unwrap();
        let line = |id: &str, at: &str, out: u64| format!(r#"{{"type":"assistant","timestamp":"{at}","message":{{"id":"{id}","usage":{{"input_tokens":1,"cache_read_input_tokens":100,"output_tokens":{out}}}}}}}"#);
        let now = chrono::DateTime::parse_from_rfc3339("2026-12-25T12:00:00Z").unwrap().timestamp();
        // Two lines of one answer, one late in the evening that is already tomorrow two hours to the east, one too old.
        std::fs::write(project.join("a.jsonl"), [line("m1", "2026-12-24T10:00:00Z", 1), line("m1", "2026-12-24T10:00:01Z", 9), line("m2", "2026-12-24T23:00:00Z", 4), line("m0", "2026-11-01T10:00:00Z", 5), "not json \"usage\" \"assistant\"".into()].join("\n")).unwrap();
        std::fs::write(project.join("b.jsonl"), line("m1", "2026-12-24T10:00:00Z", 9)).unwrap();
        let days = claude_days(dir.path(), 30, 120, now);
        assert_eq!(days, BTreeMap::from([("2026-12-24".to_string(), 110), ("2026-12-25".to_string(), 105)]));
    }
}
