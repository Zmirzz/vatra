//! What is never done just because an AI chose it.

/// How a press must be treated.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Care {
    Fine,
    /// Ask first.
    Ask,
    /// Not offered at all, since nobody asked for it.
    Hide,
}

/// Always asked for, even when the person said so: a wrong press here costs money or can't be undone.
const ALWAYS: [&str; 12] = ["buy", "pay", "purchase", "place order", "place your order", "checkout", "check out", "delete", "erase", "uninstall", "format", "transfer"];
/// Asked for unless the person's own words name it.
const NAMED: [&str; 18] = ["send", "submit", "post", "publish", "share", "remove", "discard", "leave", "sign out", "log out", "logout", "unsubscribe", "subscribe", "install", "accept", "agree", "block", "report"];
const CLOSING: [&str; 6] = ["close", "quit", "exit", "shut", "get rid", "leave"];

fn has(text: &str, word: &str) -> bool {
    let text: String = text.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let text = format!(" {} ", text.split_whitespace().collect::<Vec<_>>().join(" "));
    text.contains(&format!(" {word} "))
}

/// How to treat pressing `name` after the person said `said`.
pub fn care(name: &str, said: &str) -> Care {
    if closes(name) {
        return if CLOSING.iter().any(|word| has(said, word)) { Care::Ask } else { Care::Hide };
    }
    // A headline that contains the word is not a button that does it.
    if name.split_whitespace().count() > 6 {
        return Care::Fine;
    }
    if ALWAYS.iter().any(|word| has(name, word)) {
        return Care::Ask;
    }
    match NAMED.iter().find(|word| has(name, word)) {
        Some(word) if !has(said, word) => Care::Ask,
        _ => Care::Fine,
    }
}

/// The X of a tab or a window. Browsers call it only "Close".
fn closes(name: &str) -> bool {
    let name = name.trim().to_lowercase();
    matches!(name.as_str(), "close" | "close tab" | "close window" | "close button") || name.starts_with("close tab ")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tabs_are_not_even_offered_for_closing() {
        assert_eq!(care("Close", "not chess"), Care::Hide);
        assert_eq!(care("Close tab", "play a match"), Care::Hide);
        assert_eq!(care("Close", "close the settings"), Care::Ask);
    }

    #[test]
    fn money_and_loss_are_always_asked() {
        assert_eq!(care("Delete", "delete this message"), Care::Ask);
        assert_eq!(care("Buy now", "buy it"), Care::Ask);
    }

    #[test]
    fn other_risks_are_asked_unless_named() {
        assert_eq!(care("Send", "answer this one"), Care::Ask);
        assert_eq!(care("Send", "send it"), Care::Fine);
        assert_eq!(care("Leave Server", "mute me"), Care::Ask);
        assert_eq!(care("Settings", "open the settings"), Care::Fine);
        assert_eq!(care("Man asked to leave after he refused to pay the bill twice", "open the story about the bill"), Care::Fine);
    }
}
