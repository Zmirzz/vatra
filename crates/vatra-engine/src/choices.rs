//! Small choices a local model makes about a turn before it starts: whether to think first, and which of the tools
//! that are not in its list the request needs. The model that answers makes them itself, in a few tokens, so nothing
//! else has to be downloaded or kept in memory. A choice that can't be made leaves the turn as it would have been.

use crate::mcp::ToolDef;
use crate::model::ModelDriver;

/// The effort of a turn that is answered without thinking first.
pub const NO_THINKING: &str = "none";
const MAX_PICKS: usize = 5;
/// How many tools a choice can list; the rest stay with ToolSearch.
const MAX_LISTED: usize = 200;
const SHOWN_PARAMETERS: usize = 6;
/// A long message is judged by its start and its end.
const HEAD_CHARS: usize = 1500;
const TAIL_CHARS: usize = 400;

const THINKING: &str = "\
You sort requests, you never answer them. Reply with one word.
THINK: maths, logic puzzles, riddles and trick questions, planning with real limits, weighing options or advice on a decision.
DIRECT: everything else: greetings, simple facts and short explanations, translating, writing or rewriting text, using a tool or opening, finding or changing something.";

/// Whether the request can be answered without thinking first. False when the model can't say.
pub(crate) async fn answers_directly(driver: &dyn ModelDriver, prompt: &str) -> bool {
    if prompt.trim().is_empty() || !driver.can_skip_thinking().await {
        return false;
    }
    let question = format!("Request: {}\n\nOne word, THINK or DIRECT:", shortened(prompt));
    let answer = driver.quick_answer(THINKING, &question, 4).await;
    answer.is_some_and(|answer| answer.trim().to_uppercase().starts_with("DIRECT"))
}

/// The names of the tools the request most likely needs, best first. Empty when none fits or the model can't say.
pub(crate) async fn pick_tools(driver: &dyn ModelDriver, prompt: &str, tools: &[ToolDef]) -> Vec<String> {
    if prompt.trim().is_empty() || tools.is_empty() || tools.len() > MAX_LISTED {
        return vec![];
    }
    let list: Vec<String> = tools.iter().zip(1..).map(|(tool, number)| format!("{number} {}", line(tool))).collect();
    let system = format!(
        "You pick tools, you never answer. These are the tools:\n{}\n\nReply with the numbers of the tools that fit the \
         request best, best first, at most {MAX_PICKS}, separated by commas. Reply 0 if none fits.",
        list.join("\n")
    );
    let answer = driver.quick_answer(&system, &format!("Request: {}", shortened(prompt)), 24).await.unwrap_or_default();
    picked(&answer, tools)
}

/// The tool as `server__name(parameter, parameter)`.
fn line(tool: &ToolDef) -> String {
    let parameters: Vec<&str> = tool.parameters["properties"]
        .as_object()
        .map(|properties| properties.keys().take(SHOWN_PARAMETERS).map(String::as_str).collect())
        .unwrap_or_default();
    format!("{}({})", tool.name.trim_start_matches("mcp__"), parameters.join(", "))
}

fn picked(answer: &str, tools: &[ToolDef]) -> Vec<String> {
    let mut names: Vec<String> = vec![];
    for number in answer.split(|c: char| !c.is_ascii_digit()).filter_map(|digits| digits.parse::<usize>().ok()) {
        let Some(tool) = number.checked_sub(1).and_then(|index| tools.get(index)) else { continue };
        if !names.contains(&tool.name) {
            names.push(tool.name.clone());
        }
    }
    names.truncate(MAX_PICKS);
    names
}

fn shortened(text: &str) -> String {
    let count = text.chars().count();
    if count <= HEAD_CHARS + TAIL_CHARS {
        return text.trim().to_string();
    }
    let head: String = text.chars().take(HEAD_CHARS).collect();
    let tail: String = text.chars().skip(count - TAIL_CHARS).collect();
    format!("{head}\n...\n{tail}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn picks_are_read_from_loose_answers() {
        let tools: Vec<ToolDef> = ["mcp__a__one", "mcp__a__two", "mcp__b__three"]
            .map(|name| ToolDef { name: name.into(), description: String::new(), parameters: json!({"properties": {"q": {}}}) })
            .to_vec();
        assert_eq!(picked("3, 1, 3, 9", &tools), ["mcp__b__three", "mcp__a__one"]);
        assert!(picked("0", &tools).is_empty() && picked("none of them", &tools).is_empty());
        assert_eq!(line(&tools[0]), "a__one(q)");
    }

    #[test]
    fn long_requests_keep_both_ends() {
        let text = format!("{}ă{}end", "a".repeat(1499), "b".repeat(5000));
        let short = shortened(&text);
        assert!(short.contains("ă\n...\n") && short.ends_with("end") && short.chars().count() < 2000);
    }
}
