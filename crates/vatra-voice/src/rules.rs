//! Commands whose meaning is certain are carried out without asking an AI: it can't get them wrong, and it takes no time.

/// One thing to do.
#[derive(Clone, Debug, PartialEq)]
pub enum Step {
    /// Open a website, by its host.
    Site(String),
    /// Open an installed program, by the name that was said. Something on the screen may be meant instead.
    Open(String),
    /// Write these words where the cursor is.
    Write(String),
    /// Look for these words: in the search field on the screen, or on the web.
    Search(String),
    Key(Key),
    Scroll(Scroll),
    /// Close the tab or the window in front.
    CloseTab,
    CloseWindow,
    Minimize,
    Maximize,
    /// Move a piece on a chess board, from one square to another.
    Move([u8; 2], [u8; 2]),
    /// The same as before, once more.
    Again,
    /// Set a slider to a number. The whole sentence is kept, because something else may be meant.
    Set { what: String, number: f64, percent: bool, said: String },
    /// Point at it instead of pressing it.
    Show(String),
    /// Anything else: the AI chooses what to press.
    Choose(String),
}

/// Where written text goes.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Place { Word, Notepad, Here }

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Key { Enter, Escape, Tab, Space, Backspace, Delete, Up, Down, Left, Right, Back, Forward, Refresh, NewTab, Copy, Paste, Undo, Redo, SelectAll, Save, PlayPause, NextTrack, Mute, VolumeUp, VolumeDown }

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Scroll { Up, Down, Top, Bottom }

/// What a sentence is, before any step is taken.
#[derive(Clone, Debug, PartialEq)]
pub enum Said {
    Stop,
    Yes,
    No,
    /// Noise, thanks, half words.
    Nothing,
    Steps(Vec<Step>),
}

const ENDINGS: [&str; 20] = ["com", "org", "net", "io", "tv", "gg", "ro", "eu", "uk", "de", "fr", "app", "dev", "ai", "co", "me", "info", "edu", "gov", "us"];
const POLITE: [&str; 21] = ["please ", "okay ", "ok ", "hey ", "vatra ", "now ", "and ", "then ", "so ", "well ", "can you ", "could you ", "would you ", "will you ", "i want you to ", "i'd like you to ", "you can ", "just ", "let's ", "um ", "uh "];
const VERBS: [&str; 33] = ["set", "solve", "watch", "read", "join", "add", "change", "open", "go", "close", "click", "press", "play", "start", "type", "write", "search", "scroll", "show", "find", "pause", "select", "choose", "minimize", "maximize", "turn", "send", "delete", "save", "copy", "paste", "log", "sign"];

fn plain(text: &str) -> String {
    let kept: String = text.to_lowercase().chars().map(|c| if c.is_alphanumeric() || c == '\'' { c } else { ' ' }).collect();
    kept.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn is_site(word: &str) -> bool {
    let word = word.trim_end_matches(['.', ',', '!', '?']);
    let parts: Vec<&str> = word.split('.').collect();
    parts.len() >= 2
        && parts.iter().all(|part| !part.is_empty() && part.chars().all(|c| c.is_ascii_alphanumeric() || c == '-'))
        && ENDINGS.contains(&parts[parts.len() - 1].to_lowercase().as_str())
}

/// Sites the way they were meant: "chess dot com" and "openchess.com" are both "chess.com".
pub fn tidy(text: &str) -> String {
    let words: Vec<&str> = text.split_whitespace().collect();
    let mut out: Vec<String> = Vec::new();
    let mut at = 0;
    while at < words.len() {
        let word = words[at];
        let ending = words.get(at + 2).map(|next| next.trim_end_matches(['.', ',', '!', '?']).to_lowercase());
        if words.get(at + 1).is_some_and(|dot| dot.eq_ignore_ascii_case("dot")) && ending.is_some_and(|ending| ENDINGS.contains(&ending.as_str())) {
            out.push(format!("{word}.{}", words[at + 2]));
            at += 3;
        } else {
            out.push(word.to_string());
            at += 1;
        }
    }
    let split = out.into_iter().flat_map(|word| {
        let lower = word.to_lowercase();
        match lower.strip_prefix("open") {
            Some(rest) if is_site(&word) && !rest.starts_with(['.', '-', 'a']) && rest.len() > 5 => vec![word[..4].to_string(), word[4..].to_string()],
            _ => vec![word],
        }
    });
    split.collect::<Vec<_>>().join(" ")
}

/// Without "okay, can you please" in front and "please" at the end.
fn core(text: &str) -> String {
    let mut rest = text.trim().trim_end_matches(['.', '!', '?', ',', ' ']).to_string();
    loop {
        let lower = rest.to_lowercase();
        let cut = POLITE.iter().find(|word| {
            let bare = word.trim_end();
            lower.starts_with(*word) || lower.strip_prefix(bare).is_some_and(|after| after.starts_with(", "))
        });
        match cut {
            Some(word) => rest = rest[word.trim_end().len()..].trim_start_matches([',', ' ']).to_string(),
            None => break,
        }
    }
    for end in [" please", ", please", " for me", " right now", " now"] {
        if rest.to_lowercase().ends_with(end) {
            rest.truncate(rest.len() - end.len());
        }
    }
    rest.trim_end_matches(['.', '!', '?', ',', ' ']).to_string()
}

pub fn understand(heard: &str) -> Said {
    let text = tidy(heard);
    let words = plain(&text);
    match words.as_str() {
        "" | "you" | "okay" | "ok" | "thank you" | "thanks" | "thanks for watching" | "thank you for watching" | "bye" | "um" | "uh" | "hmm" | "so" => return if matches!(words.as_str(), "okay" | "ok") { Said::Yes } else { Said::Nothing },
        "stop" | "stop it" | "stop that" | "cancel" | "cancel that" | "never mind" | "nevermind" | "wait stop" | "vatra stop" | "please stop" | "stop now" | "abort" => return Said::Stop,
        "yes" | "yes please" | "yeah" | "yep" | "sure" | "do it" | "go ahead" | "yes do it" | "yes go ahead" | "confirm" | "correct" | "right" => return Said::Yes,
        "no" | "nope" | "no no" | "no thanks" | "don't" | "don't do it" | "no don't" | "no stop" => return Said::No,
        _ => {}
    }
    let whole = core(&text);
    if let Some(step) = squares(&whole) {
        return Said::Steps(vec![step]);
    }
    let steps: Vec<Step> = split(&whole).iter().map(|part| one(&core(part))).collect();
    Said::Steps(steps)
}

/// "open chess.com and play a match" is two commands; "play rock and roll" is one, and dictated words are never cut.
fn split(text: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut rest = text.to_string();
    while !dictates(&rest) {
        let lower = rest.to_lowercase();
        let cut = [" and then ", ", then ", " then ", ", and ", " and ", ". ", ", "].iter().filter_map(|joint| {
            lower.match_indices(joint).find(|(at, _)| {
                let next = lower[at + joint.len()..].split_whitespace().next().unwrap_or_default();
                VERBS.contains(&next.trim_end_matches([',', '.']))
            }).map(|(at, _)| (at, joint.len()))
        }).min();
        let Some((at, length)) = cut else { break };
        parts.push(rest[..at].to_string());
        rest = rest[at + length..].to_string();
    }
    parts.push(rest);
    parts.retain(|part| !part.trim().is_empty());
    parts
}

fn dictates(text: &str) -> bool {
    let lower = text.trim_start().to_lowercase();
    ["type ", "write ", "dictate "].iter().any(|verb| lower.starts_with(verb))
}

fn after<'a>(text: &'a str, starts: &[&str]) -> Option<&'a str> {
    let lower = text.to_lowercase();
    starts.iter().find(|start| lower.starts_with(**start)).and_then(|start| text.get(start.len()..)).map(str::trim).filter(|rest| !rest.is_empty())
}

fn one(text: &str) -> Step {
    let words = plain(text);
    let key = match words.as_str() {
        "enter" | "press enter" | "hit enter" | "press return" => Some(Key::Enter),
        "escape" | "press escape" => Some(Key::Escape),
        "press tab" => Some(Key::Tab),
        "press space" | "press the space bar" | "press spacebar" => Some(Key::Space),
        "backspace" | "press backspace" => Some(Key::Backspace),
        "press delete" => Some(Key::Delete),
        "press up" | "arrow up" => Some(Key::Up),
        "press down" | "arrow down" => Some(Key::Down),
        "press left" | "arrow left" => Some(Key::Left),
        "press right" | "arrow right" => Some(Key::Right),
        "go back" | "back" | "previous page" => Some(Key::Back),
        "go forward" | "forward" => Some(Key::Forward),
        "refresh" | "reload" | "refresh the page" | "reload the page" | "refresh this page" => Some(Key::Refresh),
        "new tab" | "open a new tab" | "open new tab" => Some(Key::NewTab),
        "copy" | "copy that" | "copy this" | "copy it" => Some(Key::Copy),
        "paste" | "paste it" | "paste that" | "paste it here" => Some(Key::Paste),
        "undo" | "undo that" | "undo it" => Some(Key::Undo),
        "redo" | "redo that" => Some(Key::Redo),
        "select all" | "select everything" => Some(Key::SelectAll),
        "save" | "save it" | "save this" | "save the file" => Some(Key::Save),
        "pause the music" | "resume the music" | "stop the music" => Some(Key::PlayPause),
        "next song" | "next track" | "skip this song" => Some(Key::NextTrack),
        "mute the computer" | "mute the sound" => Some(Key::Mute),
        "volume up" | "turn it up" | "louder" | "turn the volume up" => Some(Key::VolumeUp),
        "volume down" | "turn it down" | "quieter" | "turn the volume down" => Some(Key::VolumeDown),
        _ => None,
    };
    if let Some(key) = key {
        return Step::Key(key);
    }
    if matches!(words.as_str(), "again" | "do it again" | "do that again" | "once more" | "one more time" | "same again" | "repeat that") {
        return Step::Again;
    }
    match words.as_str() {
        "scroll down" | "scroll" | "scroll down a bit" | "scroll down a little" | "scroll down more" | "keep scrolling" | "page down" | "scroll down a little bit" => return Step::Scroll(Scroll::Down),
        "scroll up" | "scroll up a bit" | "scroll up a little" | "scroll back up" | "page up" => return Step::Scroll(Scroll::Up),
        "scroll to the top" | "go to the top" | "back to the top" => return Step::Scroll(Scroll::Top),
        "scroll to the bottom" | "go to the bottom" | "scroll all the way down" => return Step::Scroll(Scroll::Bottom),
        "close this tab" | "close the tab" | "close tab" | "close this page" => return Step::CloseTab,
        "close this window" | "close the window" | "close window" | "close this app" | "close this program" => return Step::CloseWindow,
        "minimize" | "minimize this" | "minimize this window" | "minimize the window" | "minimise" | "minimise this" => return Step::Minimize,
        "maximize" | "maximize this" | "maximize this window" | "maximize the window" | "maximise" | "maximise this" => return Step::Maximize,
        _ => {}
    }
    if let Some(site) = site(text) {
        return Step::Site(site);
    }
    if let Some(words) = after(text, &["type ", "write down ", "dictate "]) {
        return Step::Write(words.trim_matches('"').to_string());
    }
    if let Some(words) = after(text, &["search for ", "search the web for ", "google ", "look up "]) {
        return Step::Search(words.trim_matches('"').to_string());
    }
    if let Some(what) = after(text, &["where is ", "where's ", "where are ", "show me where ", "point to ", "point at ", "which button "]) {
        return Step::Show(what.to_string());
    }
    if let Some(step) = slider(text) {
        return step;
    }
    if let Some(name) = after(text, &["open up ", "open the ", "open my ", "open ", "launch ", "start up "]) {
        return Step::Open(name.to_string());
    }
    Step::Choose(text.to_string())
}

/// "Set the brightness to 40 percent".
fn slider(text: &str) -> Option<Step> {
    let rest = after(text, &["set ", "turn ", "change ", "put ", "move ", "drag "])?;
    let (what, goal) = rest.to_lowercase().rfind(" to ").and_then(|at| Some((rest.get(..at)?.trim(), rest.get(at + 4..)?.trim())))?;
    let goal = goal.to_lowercase();
    let bare = ["%", "percent", "per cent"].iter().find_map(|end| goal.strip_suffix(end));
    let number = number(bare.unwrap_or(&goal).trim())?;
    Some(Step::Set { what: what.to_string(), number, percent: bare.is_some(), said: text.to_string() })
}

/// "40", "forty" or "forty five".
fn number(text: &str) -> Option<f64> {
    const SMALL: [&str; 20] = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"];
    const TENS: [&str; 8] = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
    if text.starts_with(|c: char| c.is_ascii_digit()) {
        return text.parse().ok();
    }
    let small = |word: &str| SMALL.iter().position(|name| *name == word);
    let tens = |word: &str| TENS.iter().position(|name| *name == word).map(|n| n * 10 + 20);
    let words: Vec<&str> = text.split([' ', '-']).filter(|word| !word.is_empty()).collect();
    match words[..] {
        ["hundred"] | ["one" | "a", "hundred"] => Some(100),
        [word] => small(word).or_else(|| tens(word)),
        [ten, one] => tens(ten).zip(small(one).filter(|n| (1..10).contains(n))).map(|(ten, one)| ten + one),
        _ => None,
    }.map(|n| n as f64)
}

/// Whether something that is set like this already is what the person asks for. Pressing it then would undo it.
pub fn already(state: &str, said: &str) -> bool {
    let words = plain(said);
    let words: Vec<&str> = words.split(' ').collect();
    let any = |list: &[&str]| words.iter().any(|word| list.contains(word));
    let wanted = if any(&["enable", "activate"]) {
        "on"
    } else if any(&["disable", "deactivate", "uncheck", "untick"]) {
        "off"
    } else if let Some(at) = words.iter().position(|word| matches!(*word, "turn" | "switch")) {
        // "Turn off sounds on this page", or "turn the sounds off".
        match words.get(at + 1).filter(|word| matches!(**word, "on" | "off")).or(words.last()) {
            Some(&"on") => "on",
            Some(&"off") => "off",
            _ => return false,
        }
    } else if any(&["close", "collapse"]) {
        "closed"
    } else if any(&["open", "expand"]) {
        "open"
    } else {
        return false;
    };
    // Many parts that fold open are a switch underneath, and say "on" when they are open.
    state == wanted || matches!((wanted, state), ("open", "on") | ("closed", "off"))
}

/// Two squares of a chess board: "e2 to e4", "move the knight from G one to F three".
fn squares(text: &str) -> Option<Step> {
    const NUMBERS: [&str; 8] = ["one", "two", "three", "four", "five", "six", "seven", "eight"];
    let words = plain(text);
    let words: Vec<&str> = words.split(' ').collect();
    if words.len() > 12 {
        return None;
    }
    let row = |word: &str| NUMBERS.iter().position(|name| *name == word).map(|n| n as u8).or_else(|| word.parse::<u8>().ok().filter(|n| (1..=8).contains(n)).map(|n| n - 1));
    let column = |c: u8| (b'a'..=b'h').contains(&c).then(|| c - b'a');
    let mut found = Vec::new();
    let mut at = 0;
    while at < words.len() {
        let word = words[at].as_bytes();
        if let (2, Some(x), Some(y)) = (word.len(), column(word[0]), words[at].get(1..).and_then(row)) {
            found.push([x, y]);
        } else if let (1, Some(x), Some(y)) = (word.len(), word.first().and_then(|c| column(*c)), words.get(at + 1).and_then(|next| row(next))) {
            found.push([x, y]);
            at += 1;
        }
        at += 1;
    }
    match found[..] {
        [from, to] if from != to => Some(Step::Move(from, to)),
        _ => None,
    }
}

/// The host, when opening a site is all that is asked: "chess.com", "go to chess.com, the website".
fn site(text: &str) -> Option<String> {
    let rest = after(text, &["open up ", "open the ", "open ", "go to ", "visit ", "launch ", "show me ", "take me to "]).unwrap_or(text);
    let mut words = rest.split_whitespace();
    let host = words.next().filter(|word| is_site(word))?;
    let more = plain(&words.collect::<Vec<_>>().join(" "));
    // "the website" often arrives as "de website".
    let only_names_it = more.split(' ').count() <= 2 && ["website", "site", "page"].iter().any(|word| more.ends_with(word));
    (more.is_empty() || more == "again" || only_names_it)
        .then(|| host.trim_end_matches(['.', ',', '!', '?']).to_lowercase())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn steps(text: &str) -> Vec<Step> {
        match understand(text) {
            Said::Steps(steps) => steps,
            other => panic!("{text}: {other:?}"),
        }
    }

    #[test]
    fn every_way_the_site_was_heard_opens_it() {
        for heard in ["Open chess.com.", "OpenChess.com", "Open chess dot com.", "OpenChess dot com.", "Chess.com", "Okay, open Chess.com, the website.", "go to chess.com please", "Open Chess.com, de website."] {
            assert_eq!(steps(heard), [Step::Site("chess.com".into())], "{heard}");
        }
        assert_eq!(steps("Open openai.com"), [Step::Site("openai.com".into())]);
        assert_eq!(tidy("OpenAI.com"), "OpenAI.com");
    }

    #[test]
    fn a_sentence_with_two_commands_is_two_steps() {
        assert_eq!(steps("Open chess.com and play a match."), [Step::Site("chess.com".into()), Step::Choose("play a match".into())]);
        assert_eq!(steps("Open Spotify, then play some rock and roll"), [Step::Open("Spotify".into()), Step::Choose("play some rock and roll".into())]);
    }

    #[test]
    fn dictated_words_stay_as_they_were_said() {
        assert_eq!(steps("Type hello and open the door"), [Step::Write("hello and open the door".into())]);
        assert_eq!(steps("search for cats and dogs"), [Step::Search("cats and dogs".into())]);
    }

    #[test]
    fn closing_needs_the_whole_sentence() {
        assert_eq!(steps("Close this tab."), [Step::CloseTab]);
        assert!(!steps("Not that one, close the other story").contains(&Step::CloseTab));
    }

    #[test]
    fn a_question_about_a_place_presses_nothing() {
        assert_eq!(steps("Where is the share button?"), [Step::Show("the share button".into())]);
    }

    #[test]
    fn a_slider_gets_a_number() {
        let set = |what: &str, number, percent, said: &str| Step::Set { what: what.into(), number, percent, said: said.into() };
        assert_eq!(steps("Set the brightness to 40%."), [set("the brightness", 40.0, true, "Set the brightness to 40%")]);
        assert_eq!(steps("turn the volume to forty five percent"), [set("the volume", 45.0, true, "turn the volume to forty five percent")]);
        assert_eq!(steps("set speed to 2"), [set("speed", 2.0, false, "set speed to 2")]);
        assert!(matches!(steps("Change the language to German")[..], [Step::Choose(_)]));
    }

    #[test]
    fn what_is_already_on_is_not_turned_off() {
        for said in ["turn on the captions", "Turn the captions on.", "enable captions"] {
            assert!(already("on", said) && !already("off", said), "{said}");
        }
        assert!(already("off", "turn off sounds on this page") && !already("on", "turn off sounds on this page"));
        assert!(already("open", "open the file menu") && !already("open", "close the file menu"));
        assert!(already("on", "open the details") && !already("off", "open the details"));
        assert!(!already("on", "press captions") && !already("", "turn on the captions"));
    }

    #[test]
    fn a_move_needs_two_squares() {
        let g1f3 = Step::Move([6, 0], [5, 2]);
        for said in ["Move the knight from g1 to f3.", "G one to F three", "g1 f3", "knight G1 to F3"] {
            assert_eq!(steps(said), [g1f3.clone()], "{said}");
        }
        assert!(matches!(steps("Play a match")[..], [Step::Choose(_)]));
        assert!(matches!(steps("Go to page a 2")[..], [Step::Choose(_)]));
    }

    #[test]
    fn short_answers_and_noise() {
        assert_eq!(understand("Yes, please."), Said::Yes);
        assert_eq!(understand("No."), Said::No);
        assert_eq!(understand("Stop!"), Said::Stop);
        assert_eq!(understand("Thanks for watching!"), Said::Nothing);
        assert_eq!(steps("Play a match."), [Step::Choose("Play a match".into())]);
    }
}
