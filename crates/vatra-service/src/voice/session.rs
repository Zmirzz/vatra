//! The conversation with the person: a sentence comes in, steps are taken, and the bar shows what happens.

use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use serde::Serialize;
use tokio::sync::{mpsc, oneshot};
use tokio::task::JoinHandle;
use vatra_voice::desk::{Hands, View};
use vatra_voice::rules::{Key, Said, Step, understand};
use vatra_voice::safety::{Care, care};
use vatra_voice::sound::Heard;

use super::brain::{Brain, Options};

/// Sure enough to press at once, and sure enough to at least ask.
const ACT: f64 = 0.6;
const ASK: f64 = 0.25;
/// Later steps nobody asked for in words need more.
const GO_ON: f64 = 0.75;
/// Below this, something is still missing.
const DONE: f64 = 0.3;
const MOST_STEPS: usize = 6;
const ANSWER_TIME: Duration = Duration::from_secs(20);

/// What the bar shows.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Live {
    pub microphone: bool,
    /// Somebody is speaking right now.
    pub speaking: bool,
    pub working: bool,
    /// The last sentence, as it was understood.
    pub heard: Option<String>,
    pub message: Option<Message>,
}

/// The app says these in the person's language.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Message {
    Pressed { name: String },
    Opened { name: String },
    Typed,
    Done,
    Shown { name: String },
    /// Waits for yes or no.
    Confirm { name: String },
    NotHere,
    Unsure,
    NothingChanged { name: String },
    SayWhatToType,
    Stopped,
    Problem { text: String },
}

pub enum Event {
    Speaking,
    /// How loud, for the bar.
    Level(f32),
    Sentence(Vec<f32>),
    /// Words typed instead of spoken.
    Text(String),
    Answer(bool),
    Microphone(bool),
    /// Stops what is being done, not the bar.
    Halt,
}

type Shared<T> = Arc<Mutex<T>>;

fn lock<T>(value: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    value.lock().unwrap_or_else(PoisonError::into_inner)
}

/// What one request needs. Cloned into the task that carries it out.
#[derive(Clone)]
struct Work {
    brain: Arc<Brain>,
    hands: Hands,
    apps: Arc<Vec<(String, String)>>,
    live: Shared<Live>,
    question: Shared<Option<oneshot::Sender<bool>>>,
    show: Arc<dyn Fn(&Live) + Send + Sync>,
}

impl Work {
    fn update(&self, change: impl FnOnce(&mut Live)) {
        let now = {
            let mut live = lock(&self.live);
            change(&mut live);
            live.clone()
        };
        (self.show)(&now);
    }

    fn say(&self, message: Message) {
        self.update(|live| live.message = Some(message));
    }

    async fn confirmed(&self, name: &str) -> bool {
        let (sender, answer) = oneshot::channel();
        *lock(&self.question) = Some(sender);
        self.say(Message::Confirm { name: name.into() });
        let yes = matches!(tokio::time::timeout(ANSWER_TIME, answer).await, Ok(Ok(true)));
        lock(&self.question).take();
        if !yes {
            self.say(Message::Stopped);
        }
        yes
    }

    async fn carry_out(&self, steps: Vec<Step>) {
        let last = steps.len().saturating_sub(1);
        for (index, step) in steps.into_iter().enumerate() {
            match self.step(step).await {
                Ok(true) => {}
                Ok(false) => return,
                Err(text) => return self.say(Message::Problem { text }),
            }
            if index < last {
                self.settle().await;
            }
        }
    }

    /// Waits until the screen has stayed the same for a moment, so the next step sees the finished page.
    async fn settle(&self) {
        let mut before = View::default();
        for _ in 0..16 {
            tokio::time::sleep(Duration::from_millis(500)).await;
            let Ok(Ok(view)) = self.hands.at(|desk| desk.read()).await else { return };
            if view == before && view.items.len() > 8 {
                return;
            }
            before = view;
        }
    }

    /// True when it was done and the next step may follow.
    async fn step(&self, step: Step) -> Result<bool, String> {
        match step {
            Step::Site(host) => {
                let target = format!("https://{host}");
                self.hands.at(move |desk| desk.launch(&target)).await??;
                self.say(Message::Opened { name: host });
            }
            Step::Open(name) => return self.open(&name).await,
            Step::Write(words) => {
                self.hands.at(move |desk| desk.read().and_then(|_| desk.write(&words))).await??;
                self.say(Message::Typed);
            }
            Step::Search(words) => return self.search(&words).await,
            Step::Key(key) => {
                self.hands.at(move |desk| desk.read().and_then(|_| desk.keys(key))).await??;
                self.say(Message::Done);
            }
            Step::Scroll(way) => {
                self.hands.at(move |desk| desk.read().and_then(|_| desk.scroll(way))).await??;
                self.say(Message::Done);
            }
            Step::CloseTab => {
                self.hands.at(|desk| desk.read().and_then(|_| desk.close_tab())).await??;
                self.say(Message::Done);
            }
            Step::CloseWindow => {
                self.hands.at(|desk| desk.read().and_then(|_| desk.close_window())).await??;
                self.say(Message::Done);
            }
            Step::Minimize | Step::Maximize => {
                let large = step == Step::Maximize;
                self.hands.at(move |desk| desk.read().map(|_| desk.show(large))).await??;
                self.say(Message::Done);
            }
            Step::Show(what) => {
                let view = self.hands.at(|desk| desk.read()).await??;
                match self.best(&format!("press {what}"), &view, &[], false).await? {
                    Pick::Control(index, sure) if sure >= ASK => {
                        self.hands.at(move |desk| desk.point(index)).await??;
                        self.say(Message::Shown { name: view.items[index].name.clone() });
                    }
                    _ => self.say(Message::NotHere),
                }
            }
            Step::Choose(said) => return self.pursue(&said).await,
        }
        Ok(true)
    }

    /// Something on the screen with exactly this name comes first, then a program, then whatever the AI finds.
    async fn open(&self, name: &str) -> Result<bool, String> {
        let view = self.hands.at(|desk| desk.read()).await??;
        let wanted = simple(name);
        let here = view.items.iter().position(|item| simple(&item.name) == wanted && care(&item.name, name) == Care::Fine);
        if let (None, Some((title, id))) = (here, program(&self.apps, &wanted)) {
            let target = format!("shell:AppsFolder\\{id}");
            self.hands.at(move |desk| desk.launch(&target)).await??;
            self.say(Message::Opened { name: title.clone() });
            return Ok(true);
        }
        self.pursue(&format!("open {name}")).await
    }

    async fn search(&self, words: &str) -> Result<bool, String> {
        let view = self.hands.at(|desk| desk.read()).await??;
        let field = view.items.iter().position(|item| matches!(item.kind, "field" | "list box") && item.name.to_lowercase().contains("search") && !item.name.to_lowercase().contains("address"));
        let text = words.to_string();
        match field {
            Some(index) => self.hands.at(move |desk| desk.fill(index, &text).and_then(|()| desk.keys(Key::Enter))).await??,
            None => {
                let mut target = url::Url::parse("https://www.google.com/search").map_err(|error| error.to_string())?;
                target.query_pairs_mut().append_pair("q", &text);
                self.hands.at(move |desk| desk.launch(target.as_str())).await??;
            }
        }
        self.say(Message::Typed);
        Ok(true)
    }

    async fn best(&self, said: &str, view: &View, done: &[String], more: bool) -> Result<Pick, String> {
        let mut options = options(said, view, done);
        if more {
            options.retain(|(id, _)| id != "finished");
        }
        let ranked = self.brain.choose(said, done, &options).await?;
        let Some((id, sure)) = ranked.first().cloned() else { return Ok(Pick::Other("none".into())) };
        Ok(match id.strip_prefix('b').and_then(|n| n.parse().ok()) {
            Some(index) => Pick::Control(index, sure),
            None => Pick::Other(id),
        })
    }

    /// Presses one thing after another until the request is met, looking at the screen again each time.
    async fn pursue(&self, said: &str) -> Result<bool, String> {
        let mut done: Vec<String> = Vec::new();
        let mut view = self.hands.at(|desk| desk.read()).await??;
        while done.len() < MOST_STEPS {
            let first = done.is_empty();
            // Asked on its own, because next to a list of buttons it settles for "finished" too soon.
            let names: Vec<String> = view.items.iter().take(60).map(|item| item.name.clone()).collect();
            let more = !first && self.brain.finished(said, &done, &view.title, &names).await? < DONE;
            let (index, sure) = match self.best(said, &view, &done, more).await? {
                Pick::Control(index, sure) => (index, sure),
                Pick::Other(id) => {
                    match id.as_str() {
                        "scroll_down" if first => {
                            self.hands.at(|desk| desk.scroll(vatra_voice::rules::Scroll::Down)).await??;
                            self.say(Message::Done);
                        }
                        "ignore" if first => self.update(|live| live.message = None),
                        "type" if first => self.say(Message::SayWhatToType),
                        "none" if first => self.say(Message::NotHere),
                        _ => {}
                    }
                    return Ok(!first);
                }
            };
            let name = view.items[index].name.clone();
            if !first && (!more || sure < ASK || done.contains(&name)) {
                return Ok(true);
            }
            if sure < ASK {
                self.say(Message::Unsure);
                return Ok(false);
            }
            let enough = if first { ACT } else { GO_ON };
            if (sure < enough || care(&name, said) == Care::Ask) && !self.confirmed(&name).await {
                return Ok(false);
            }
            self.hands.at(move |desk| desk.press(index)).await??;
            self.say(Message::Pressed { name: name.clone() });
            let before = view.clone();
            let (after, changed) = self.hands.at(move |desk| desk.after(&before, Duration::from_millis(2500))).await??;
            if !changed {
                // Many buttons change nothing that can be read, like "mute". That is only worth saying.
                self.say(Message::NothingChanged { name });
                return Ok(true);
            }
            done.push(name);
            tokio::time::sleep(Duration::from_millis(500)).await;
            view = self.hands.at(|desk| desk.read()).await?.unwrap_or(after);
        }
        Ok(true)
    }
}

enum Pick {
    Control(usize, f64),
    Other(String),
}

/// What can be done now, in the words the decision model was tested with.
fn options(said: &str, view: &View, done: &[String]) -> Options {
    let mut options: Options = view
        .items
        .iter()
        .enumerate()
        .filter(|(_, item)| care(&item.name, said) != Care::Hide)
        .map(|(index, item)| (format!("b{index}"), format!("Press the {} {}", item.kind, item.name)))
        .collect();
    if done.is_empty() {
        options.push(("scroll_down".into(), "Scroll the page down".into()));
        options.push(("type".into(), "Type or search for words the person said".into()));
        options.push(("ignore".into(), "Do nothing: these words are not a request to the computer".into()));
        options.push(("none".into(), "None of these does what the person asks: ask them".into()));
    } else {
        options.push(("finished".into(), "Nothing more: what the person asked for has been done".into()));
    }
    options
}

fn simple(name: &str) -> String {
    let words: String = name.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let words: Vec<&str> = words.split_whitespace().filter(|word| !matches!(*word, "the" | "app" | "program" | "my")).collect();
    words.join(" ")
}

/// An installed program with this name, or the only sensible one that begins with it.
fn program<'a>(apps: &'a [(String, String)], wanted: &str) -> Option<&'a (String, String)> {
    if wanted.is_empty() {
        return None;
    }
    let close = |name: &str| name.replace(' ', "") == wanted.replace(' ', "");
    apps.iter().find(|(name, _)| close(&simple(name))).or_else(|| {
        apps.iter().filter(|(name, _)| format!(" {} ", simple(name)).contains(&format!(" {wanted} ")) && !simple(name).contains("uninstall")).min_by_key(|(name, _)| name.len())
    })
}

/// What the Start menu offers: names and ids.
async fn installed_programs() -> Vec<(String, String)> {
    let mut command = tokio::process::Command::new("powershell");
    command.args(["-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ForEach-Object { $_.Name + \"`t\" + $_.AppID }"]);
    command.stdin(std::process::Stdio::null()).kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(0x0800_0000);
    let Ok(Ok(output)) = tokio::time::timeout(Duration::from_secs(20), command.output()).await else { return Vec::new() };
    String::from_utf8_lossy(&output.stdout).lines().filter_map(|line| line.split_once('\t')).map(|(name, id)| (name.trim().to_string(), id.trim().to_string())).collect()
}

/// Runs until `events` ends.
pub async fn run(brain: Arc<Brain>, events: mpsc::UnboundedSender<Event>, mut inbox: mpsc::UnboundedReceiver<Event>, show: Arc<dyn Fn(&Live) + Send + Sync>, loud: impl Fn(f32) + Send + 'static, listen: bool) -> Result<JoinHandle<()>, String> {
    let work = Work { brain, hands: Hands::new()?, apps: Arc::new(installed_programs().await), live: Shared::default(), question: Shared::default(), show };
    let microphone = |events: &mpsc::UnboundedSender<Event>| {
        let events = events.downgrade();
        vatra_voice::microphone::listen(move |heard| {
            let Some(events) = events.upgrade() else { return };
            let _ = match heard {
                Heard::Begins => events.send(Event::Speaking),
                Heard::Level(level) => events.send(Event::Level(level)),
                Heard::Sentence(sound) => events.send(Event::Sentence(sound)),
                Heard::Nothing => Ok(()),
            };
        })
    };
    let events = events.downgrade();
    let mut open = None;
    if listen && let Some(events) = events.upgrade() {
        match microphone(&events) {
            Ok(opened) => open = Some(opened),
            Err(text) => work.say(Message::Problem { text }),
        }
    }
    work.update(|live| live.microphone = open.is_some());
    Ok(tokio::spawn(async move {
        let mut job: Option<JoinHandle<()>> = None;
        let halt = |job: &mut Option<JoinHandle<()>>, work: &Work| {
            lock(&work.question).take();
            job.take().is_some_and(|job| {
                let running = !job.is_finished();
                job.abort();
                running
            })
        };
        while let Some(event) = inbox.recv().await {
            let text = match event {
                Event::Level(level) => {
                    loud(level);
                    continue;
                }
                Event::Speaking => {
                    work.update(|live| live.speaking = true);
                    continue;
                }
                Event::Sentence(sound) => {
                    // Writing it down takes a moment, and the bar shows that something happens.
                    work.update(|live| (live.speaking, live.working) = (false, true));
                    let names = work.hands.at(|desk| desk.names()).await.unwrap_or_default();
                    let heard = work.brain.hear(&sound, &names).await;
                    let busy = job.as_ref().is_some_and(|job| !job.is_finished());
                    work.update(|live| live.working = busy);
                    match heard {
                        Ok(text) => text,
                        Err(text) => {
                            work.say(Message::Problem { text });
                            continue;
                        }
                    }
                }
                Event::Text(text) => text,
                Event::Answer(yes) => {
                    if let Some(question) = lock(&work.question).take() {
                        let _ = question.send(yes);
                    }
                    continue;
                }
                Event::Microphone(on) => {
                    open = None;
                    if on && let Some(events) = events.upgrade() {
                        match microphone(&events) {
                            Ok(opened) => open = Some(opened),
                            Err(text) => work.say(Message::Problem { text }),
                        }
                    }
                    work.update(|live| (live.microphone, live.speaking) = (open.is_some(), false));
                    continue;
                }
                Event::Halt => {
                    if halt(&mut job, &work) {
                        work.update(|live| (live.working, live.message) = (false, Some(Message::Stopped)));
                    }
                    continue;
                }
            };
            let said = understand(&text);
            let asked = lock(&work.question).is_some();
            let steps = match said {
                Said::Nothing => continue,
                Said::Yes | Said::No if asked => {
                    if let Some(question) = lock(&work.question).take() {
                        let _ = question.send(said == Said::Yes);
                    }
                    continue;
                }
                Said::Yes => continue,
                Said::Stop | Said::No => {
                    if halt(&mut job, &work) {
                        work.update(|live| (live.working, live.message) = (false, Some(Message::Stopped)));
                    }
                    continue;
                }
                Said::Steps(steps) => steps,
            };
            // New words replace the request before them.
            halt(&mut job, &work);
            work.update(|live| (live.heard, live.message, live.working) = (Some(vatra_voice::rules::tidy(&text)), None, true));
            let task = work.clone();
            job = Some(tokio::spawn(async move {
                task.carry_out(steps).await;
                task.update(|live| live.working = false);
            }));
        }
        halt(&mut job, &work);
        drop(open);
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use vatra_voice::desk::Item;

    fn view(names: &[&str]) -> View {
        View { items: names.iter().map(|name| Item { kind: "button", name: (*name).into() }).collect(), ..View::default() }
    }

    #[test]
    fn closing_is_not_a_choice_unless_the_person_said_it() {
        let view = view(&["Close", "Play"]);
        let ids = |said: &str| options(said, &view, &[]).into_iter().map(|(id, _)| id).collect::<Vec<_>>();
        assert!(!ids("not chess").contains(&"b0".to_string()) && ids("not chess").contains(&"b1".to_string()));
        assert!(ids("close the message").contains(&"b0".to_string()));
    }

    #[test]
    fn a_program_is_found_by_the_name_people_use() {
        let apps: Vec<(String, String)> = ["Uninstall Discord", "Discord", "Google Chrome", "Visual Studio Code", "Settings"].iter().map(|name| (name.to_string(), format!("id {name}"))).collect();
        assert_eq!(program(&apps, &simple("Discord")).unwrap().0, "Discord");
        assert_eq!(program(&apps, &simple("Chrome")).unwrap().0, "Google Chrome");
        assert_eq!(program(&apps, &simple("the settings app")).unwrap().0, "Settings");
        assert!(program(&apps, &simple("cat pictures")).is_none());
    }
}
