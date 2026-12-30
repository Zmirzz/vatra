//! The conversation with the person: a sentence comes in, steps are taken, and the bar shows what happens.

use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use serde::Serialize;
use tokio::sync::{mpsc, oneshot};
use tokio::task::JoinHandle;
use vatra_voice::desk::{Hands, Picture, View};
use vatra_voice::rules::{Key, Place, Said, Step, already, understand};
use vatra_voice::safety::{Care, care};
use vatra_voice::sound::Heard;

use super::brain::{Brain, Kind, Options};
use super::texts;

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
    /// One model makes room for another, which takes a few seconds.
    pub switching: bool,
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
    /// Found by looking; the mouse points at it. Waits for yes or no.
    ConfirmSeen { name: String },
    /// A page with the text was found. Waits for yes or no.
    ConfirmText { name: String },
    TextNotFound,
    Looking,
    /// The model that writes is on its way.
    GettingReady,
    Writing,
    Wrote { name: String },
    /// Nothing on this computer can write yet.
    NeedWriter,
    NoBoard,
    Moved { name: String },
    /// It is already set the way the person wants.
    AlreadySo { name: String },
    /// A slider, with where it is now.
    Set { name: String },
    /// Something else came to the place that was going to be pressed.
    ScreenChanged,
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

/// Who thinks up new texts.
#[derive(Clone)]
pub struct Writer {
    pub service: std::sync::Weak<crate::Service>,
    pub agent: Option<String>,
}

/// What was asked and done lately. Every part that decides something gets the same memory.
#[derive(Default)]
struct Memory {
    past: std::collections::VecDeque<String>,
    steps: Vec<Step>,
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
    writer: Writer,
    memory: Shared<Memory>,
    /// The last sentence, to listen to it again. It is gone with the next one.
    sound: Shared<Option<Arc<Vec<f32>>>>,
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
        self.agreed(Message::Confirm { name: name.into() }).await
    }

    async fn agreed(&self, question: Message) -> bool {
        let (sender, answer) = oneshot::channel();
        *lock(&self.question) = Some(sender);
        self.say(question);
        let yes = matches!(tokio::time::timeout(ANSWER_TIME, answer).await, Ok(Ok(true)));
        lock(&self.question).take();
        if !yes {
            self.say(Message::Stopped);
        }
        yes
    }

    /// Keeps the last few requests, with what came of them.
    fn remember(&self, request: &str) {
        let done = match &lock(&self.live).message {
            Some(Message::Pressed { name } | Message::Opened { name } | Message::Wrote { name } | Message::Moved { name } | Message::Set { name } | Message::Shown { name }) => name.clone(),
            Some(Message::Done | Message::Typed) => "done".into(),
            _ => return,
        };
        let mut memory = lock(&self.memory);
        memory.past.push_back(format!("\"{request}\": {done}"));
        if memory.past.len() > 4 {
            memory.past.pop_front();
        }
    }

    async fn carry_out(&self, steps: Vec<Step>) {
        // A request that was stopped while another model wrote leaves the card to that one.
        if self.brain.away().await {
            self.update(|live| live.switching = true);
            if let Some(models) = self.writer.service.upgrade().and_then(|service| service.agents().models()) {
                let _ = models.stop().await;
            }
            let ready = self.brain.ready().await;
            self.update(|live| live.switching = false);
            if let Err(text) = ready {
                return self.say(Message::Problem { text });
            }
        }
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
                    _ => {
                        let picture = self.hands.at(|desk| desk.picture()).await??;
                        match self.seen(&picture, &what).await? {
                            Some((spot, _)) => {
                                self.hands.at(move |desk| desk.point_spot(spot)).await??;
                                self.say(Message::Shown { name: what });
                            }
                            None => self.say(Message::NotHere),
                        }
                    }
                }
            }
            Step::Set { what, number, percent, said } => return self.set(&what, number, percent, &said).await,
            Step::Move(from, to) => return self.move_piece(from, to).await,
            Step::Again => {
                let steps = std::mem::take(&mut lock(&self.memory).steps);
                for step in &steps {
                    if *step != Step::Again && !Box::pin(self.step(step.clone())).await? {
                        break;
                    }
                }
                lock(&self.memory).steps = steps;
            }
            Step::Choose(said) => {
                let (kind, sure) = self.brain.kind(&said).await?;
                match kind {
                    // "Write a comment" can also be a button. What is on the screen comes first.
                    Kind::New | Kind::Existing if sure >= ASK && !self.is_button(&said).await? => return self.compose(&said, kind).await,
                    // Whether it was meant for the computer at all is judged with the screen in view: "go home" is a button.
                    _ => return self.pursue(&said).await,
                }
            }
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

    /// Sets a slider on the screen to a number. Without one, the words may still mean something else.
    async fn set(&self, what: &str, number: f64, percent: bool, said: &str) -> Result<bool, String> {
        let view = self.hands.at(|desk| desk.read()).await??;
        let sliders: Vec<usize> = (0..view.items.len()).filter(|index| view.items[*index].kind == "slider").collect();
        let wanted = simple(what);
        let named: Vec<usize> = sliders.iter().copied().filter(|index| {
            let name = simple(&view.items[*index].name);
            !wanted.is_empty() && !name.is_empty() && (format!(" {name} ").contains(&format!(" {wanted} ")) || format!(" {wanted} ").contains(&format!(" {name} ")))
        }).collect();
        let index = match (&named[..], sliders.is_empty()) {
            ([one], _) => *one,
            (_, true) => return self.pursue(said).await,
            _ => {
                let mut options: Options = sliders.iter().map(|index| (format!("b{index}"), format!("Set the slider {}", view.items[*index].label()))).collect();
                options.push(("none".into(), "None of these sliders is meant".into()));
                let (id, sure) = self.brain.choose(said, &[], &[], &options).await?.into_iter().next().unwrap_or_default();
                match id.strip_prefix('b').and_then(|n| n.parse().ok()) {
                    Some(index) if sure >= ACT => index,
                    _ => return self.pursue(said).await,
                }
            }
        };
        let now = self.hands.at(move |desk| desk.set(index, number, percent)).await??;
        self.say(Message::Set { name: format!("{}: {now}", view.items[index].name) });
        Ok(true)
    }

    /// Where something is on the screen, by its looks, and whether a closer second look found it in the same place.
    /// One look alone was wrong nearly half of the time; two that agree were right about nine times in ten.
    async fn seen(&self, picture: &Picture, what: &str) -> Result<Option<((i32, i32), bool)>, String> {
        if !self.brain.can_see().await {
            return Ok(None);
        }
        let encode = |picture: &Picture| base64::Engine::encode(&base64::engine::general_purpose::STANDARD, &picture.file);
        let Some((x, y)) = self.brain.find(&encode(picture), what).await? else { return Ok(None) };
        let spot = picture.spot(x, y);
        let detail = self.hands.at(move |desk| desk.detail(spot)).await??;
        let again = self.brain.point(&encode(&detail), what).await?.map(|(x, y)| detail.spot(x, y));
        // The first look sees the whole window and is right more often; the second only confirms it.
        Ok(Some((spot, again.is_some_and(|again| picture.close(spot, again)))))
    }

    /// Clicks what only the eyes can find. None when it isn't there either.
    async fn look_for(&self, said: &str) -> Result<Option<bool>, String> {
        let Some((what, direct)) = thing(said) else { return Ok(None) };
        if !self.brain.can_see().await {
            return Ok(None);
        }
        self.say(Message::Looking);
        let before = self.hands.at(|desk| desk.picture()).await??;
        let Some((spot, sure)) = self.seen(&before, &what).await? else { return Ok(None) };
        let name = self.hands.at(move |desk| desk.name_at(spot)).await?;
        let careful = care(&name, said);
        if careful == Care::Hide {
            return Ok(None);
        }
        // "Click the crown" names a thing. Anything vaguer gets a look at what was found first.
        let mut expected = before.clone();
        if !direct || !sure || careful == Care::Ask {
            self.hands.at(move |desk| desk.point_spot(spot)).await??;
            // Things often light up under the mouse, so this is how it looks while the question waits.
            tokio::time::sleep(Duration::from_millis(250)).await;
            expected = self.hands.at(|desk| desk.picture()).await??;
            if !self.agreed(Message::ConfirmSeen { name: what.clone() }).await {
                return Ok(Some(false));
            }
        }
        let now = self.hands.at(|desk| desk.picture()).await??;
        if !now.same_at(&expected, spot) {
            self.say(Message::ScreenChanged);
            return Ok(Some(false));
        }
        self.hands.at(move |desk| desk.click_spots(&[spot])).await??;
        tokio::time::sleep(Duration::from_millis(700)).await;
        let after = self.hands.at(|desk| desk.picture()).await??;
        self.say(if after.differs(&before) { Message::Pressed { name: what } } else { Message::NothingChanged { name: what } });
        Ok(Some(true))
    }

    /// Clicks one square and then the other. The person chooses the move; Vatra only has the hands.
    async fn move_piece(&self, from: [u8; 2], to: [u8; 2]) -> Result<bool, String> {
        self.hands.at(|desk| desk.read()).await??;
        let picture = self.hands.at(|desk| desk.picture()).await??;
        let encoded = base64::Engine::encode(&base64::engine::general_purpose::STANDARD, &picture.file);
        let board = if self.brain.can_see().await { self.brain.board(&encoded).await? } else { None };
        let Some(board) = board.filter(|board| is_square(board, &picture)) else {
            self.say(Message::NoBoard);
            return Ok(false);
        };
        let turned = black_below(&board, &picture);
        let spots = [from, to].map(|square| {
            let (x, y) = middle(&board, square, turned);
            picture.spot(x, y)
        });
        self.hands.at(move |desk| desk.click_spots(&spots)).await??;
        let name = |square: [u8; 2]| format!("{}{}", char::from(b'a' + square[0]), square[1] + 1);
        self.say(Message::Moved { name: format!("{} → {}", name(from), name(to)) });
        Ok(true)
    }

    /// Whether a button carries nearly the words that were said.
    async fn is_button(&self, said: &str) -> Result<bool, String> {
        let view = self.hands.at(|desk| desk.read()).await??;
        let said = simple(said);
        Ok(view.items.iter().any(|item| {
            let name = simple(&item.name);
            name.contains(' ') && (name == said || said.ends_with(&name) || name.starts_with(&said))
        }))
    }

    /// An existing text is found on the web and copied; a new one is written by an AI. Then it goes where it was asked for.
    async fn compose(&self, said: &str, kind: Kind) -> Result<bool, String> {
        self.say(Message::Looking);
        let place = self.brain.place(said).await?;
        if kind == Kind::Existing {
            let Some((name, text)) = self.existing(said).await? else { return Ok(false) };
            self.put(text, place).await?;
            self.say(Message::Wrote { name });
            return Ok(true);
        }
        let (Some(service), Some(agent)) = (self.writer.service.upgrade(), self.writer.agent.clone()) else {
            self.say(Message::NeedWriter);
            return Ok(false);
        };
        let Some((slug, models)) = agent.strip_prefix(crate::models::AGENT_PREFIX).zip(service.agents().models()) else {
            self.say(Message::Writing);
            let text = service.agents().complete_text(Some(&agent), WRITING, said).await?;
            self.put(text, place).await?;
            self.say(Message::Wrote { name: String::new() });
            return Ok(true);
        };
        self.update(|live| (live.switching, live.message) = (true, Some(Message::GettingReady)));
        let written = self.brain.with_free_card(async {
            models.start(slug).await?;
            self.update(|live| (live.switching, live.message) = (false, Some(Message::Writing)));
            let text = service.agents().complete_text(Some(&agent), WRITING, said).await;
            // Its place on the graphics card is needed again.
            let _ = models.stop().await;
            // The person gets the text first. The other models can come back while they read it.
            self.put(text?, place).await?;
            self.update(|live| (live.switching, live.message) = (true, Some(Message::Wrote { name: String::new() })));
            Ok::<_, String>(())
        }).await;
        self.update(|live| live.switching = false);
        written??;
        Ok(true)
    }

    async fn put(&self, text: String, place: Place) -> Result<(), String> {
        let text = text.trim().to_string() + "\n";
        self.hands.at_most(Duration::from_secs(40), move |desk| {
            match place {
                Place::Word => desk.new_document(true)?,
                Place::Notepad => desk.new_document(false)?,
                Place::Here => desk.read().map(|_| ())?,
            }
            desk.paste(&text)
        }).await?
    }

    /// The name and the words of a text that exists. None when it isn't found or the person doesn't want this one.
    async fn existing(&self, said: &str) -> Result<Option<(String, String)>, String> {
        let service = self.writer.service.upgrade().ok_or("Vatra is closing.")?;
        let mut heard = vec![said.to_string()];
        let languages: Vec<(&str, &str)> = vatra_voice::desk::languages().into_iter().take(2).collect();
        let codes: Vec<&str> = languages.iter().map(|(_, code)| *code).collect();
        // Names come from any language, so it listens again in the ones this person types in.
        let sound = lock(&self.sound).clone();
        if let Some(sound) = sound {
            for (name, _) in &languages {
                let again = self.brain.hear_in(name, &sound, &[]).await?;
                if !again.is_empty() && !heard.contains(&again) {
                    heard.push(again);
                }
            }
        }
        let web = service.agents().search_chain(service.store())?;
        let pages = texts::find(&self.brain, &web, &heard, &codes).await?;
        let mut asked = 0;
        for hit in &pages {
            // A page that can't be read, or is only about the text, is no reason to give up: the next one may have it.
            let Ok(text) = texts::read(&self.brain, &heard, hit).await else { continue };
            let name = texts::title(hit);
            if !self.agreed(Message::ConfirmText { name: name.clone() }).await {
                asked += 1;
                if asked == 2 {
                    return Ok(None);
                }
                // Not this one. The next page may be what was meant.
                self.say(Message::Looking);
                continue;
            }
            self.say(Message::Writing);
            return Ok(Some((name, text)));
        }
        self.say(Message::TextNotFound);
        Ok(None)
    }

    async fn best(&self, said: &str, view: &View, done: &[String], more: bool) -> Result<Pick, String> {
        let mut options = options(said, view, done);
        if more {
            options.retain(|(id, _)| id != "finished");
        }
        let past: Vec<String> = if refers(said) { lock(&self.memory).past.iter().cloned().collect() } else { Vec::new() };
        let ranked = self.brain.choose(said, done, &past, &options).await?;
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
            let names: Vec<String> = view.items.iter().take(60).map(|item| item.label()).collect();
            let more = !first && self.brain.finished(said, &done, &view.title, &names).await? < DONE;
            let (index, sure) = match self.best(said, &view, &done, more).await? {
                Pick::Control(index, sure) => (index, sure),
                Pick::Other(id) => {
                    // No button has that name. Maybe it can be seen.
                    if (first && matches!(id.as_str(), "none" | "type")) || (more && id == "finished") {
                        if let Some(seen) = self.look_for(said).await? {
                            return Ok(seen);
                        }
                    }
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
            // A menu that is open, or a switch that is on. Lists of folders are left out: opening one means going there.
            let item = &view.items[index];
            if sure >= ASK && !matches!(item.kind, "item" | "tab") && already(&item.state, said) {
                if first {
                    self.say(Message::AlreadySo { name });
                }
                return Ok(true);
            }
            if !first && (!more || sure < ASK || done.contains(&name)) {
                return Ok(true);
            }
            if sure < ASK {
                if let Some(seen) = self.look_for(said).await? {
                    return Ok(seen);
                }
                self.say(Message::Unsure);
                return Ok(false);
            }
            let enough = if first { ACT } else { GO_ON };
            // A name that only half fits is worth less than a look at what was asked for.
            if first && sure < enough && thing(said).is_some_and(|(_, direct)| direct) && let Some(seen) = self.look_for(said).await? {
                return Ok(seen);
            }
            if (sure < enough || care(&name, said) == Care::Ask) && !self.confirmed(&name).await {
                return Ok(false);
            }
            let looked = self.hands.at(|desk| desk.picture()).await?.ok();
            self.hands.at(move |desk| desk.press(index)).await??;
            self.say(Message::Pressed { name: name.clone() });
            let before = view.clone();
            let (after, changed) = self.hands.at(move |desk| desk.after(&before, Duration::from_millis(2500))).await??;
            if !changed {
                // Some buttons change only what can be seen, like a picture. Without even that, it is worth saying.
                let looks = self.hands.at(|desk| desk.picture()).await?.ok();
                if !looks.zip(looked).is_some_and(|(after, before)| after.differs(&before)) {
                    self.say(Message::NothingChanged { name });
                }
                return Ok(true);
            }
            done.push(name);
            tokio::time::sleep(Duration::from_millis(500)).await;
            view = self.hands.at(|desk| desk.read()).await?.unwrap_or(after);
        }
        Ok(true)
    }
}

const WRITING: &str = "Write exactly the text the person asks for, ready to be put into their document. Answer only with that text: no introduction, no explanation, no Markdown. Write in the language the person asks for, otherwise in the language of the request. Leave a gap like [name] for anything you don't know.";

/// Words that only make sense with what was said before.
fn refers(said: &str) -> bool {
    said.to_lowercase().split(|c: char| !c.is_alphanumeric()).any(|word| matches!(word, "it" | "that" | "this" | "one" | "ones" | "next" | "other" | "another" | "same" | "there" | "them" | "instead" | "back" | "also"))
}

/// What to look for, and whether the person named a thing to press: "click the red crown" is "the red crown".
fn thing(said: &str) -> Option<(String, bool)> {
    let lower = said.trim().to_lowercase();
    let found = ["click on ", "click ", "press on ", "press ", "tap on ", "tap ", "select ", "choose ", "pick ", "hit ", "open "].iter().find_map(|verb| lower.strip_prefix(verb));
    let what = found.unwrap_or(&lower).trim_end_matches(['.', '!', '?']);
    // Without a thing there is nothing to look for: "not that one".
    if what.is_empty() || what.split(' ').count() > 12 || (found.is_none() && !["the ", "a ", "an "].iter().any(|article| format!(" {what}").contains(&format!(" {article}")))) {
        return None;
    }
    let named = ["the ", "a ", "an ", "my ", "this ", "that "].iter().any(|article| what.starts_with(article));
    Some((if named { what.to_string() } else { format!("the {what}") }, found.is_some()))
}

/// A real board is square, and larger than an icon.
fn is_square(board: &[f64; 4], picture: &Picture) -> bool {
    let (wide, high) = ((board[2] - board[0]) * f64::from(picture.width), (board[3] - board[1]) * f64::from(picture.height));
    high > 120.0 && (wide / high - 1.0).abs() < 0.08
}

/// The middle of a square, with white below unless the board is turned.
fn middle(board: &[f64; 4], square: [u8; 2], turned: bool) -> (f64, f64) {
    let (column, row) = if turned { (7 - square[0], square[1]) } else { (square[0], 7 - square[1]) };
    let part = |from: f64, to: f64, n: u8| from + (to - from) * (f64::from(n) + 0.5) / 8.0;
    (part(board[0], board[2], column), part(board[1], board[3], row))
}

/// Black plays from below when the two lowest rows are darker than the two highest ones.
fn black_below(board: &[f64; 4], picture: &Picture) -> bool {
    let light = |rows: [u8; 2]| -> u32 {
        rows.iter().flat_map(|row| (0..8).map(move |column| [column, *row])).map(|square| {
            let (x, y) = middle(board, square, false);
            u32::from(picture.light(x, y))
        }).sum()
    };
    light([0, 1]) + 200 < light([6, 7])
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
        // Sliders are set to a number, not pressed. How a switch is set stays out: it made the model miss 5 of 28, and
        // `already` decides that without it.
        .filter(|(_, item)| item.kind != "slider" && care(&item.name, said) != Care::Hide)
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
pub async fn run(brain: Arc<Brain>, writer: Writer, events: mpsc::UnboundedSender<Event>, mut inbox: mpsc::UnboundedReceiver<Event>, show: Arc<dyn Fn(&Live) + Send + Sync>, loud: impl Fn(f32) + Send + 'static, listen: bool) -> Result<JoinHandle<()>, String> {
    let work = Work { brain, hands: Hands::new()?, apps: Arc::new(installed_programs().await), live: Shared::default(), question: Shared::default(), show, writer, memory: Shared::default(), sound: Shared::default() };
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
                    *lock(&work.sound) = Some(Arc::new(sound));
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
                Event::Text(text) => {
                    lock(&work.sound).take();
                    text
                }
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
                        work.update(|live| (live.working, live.switching, live.message) = (false, false, Some(Message::Stopped)));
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
                        work.update(|live| (live.working, live.switching, live.message) = (false, false, Some(Message::Stopped)));
                    }
                    continue;
                }
                Said::Steps(steps) => steps,
            };
            // New words replace the request before them.
            halt(&mut job, &work);
            work.update(|live| (live.heard, live.message, live.working) = (Some(vatra_voice::rules::tidy(&text)), None, true));
            let task = work.clone();
            let request = vatra_voice::rules::tidy(&text);
            job = Some(tokio::spawn(async move {
                if !steps.contains(&Step::Again) {
                    lock(&task.memory).steps = steps.clone();
                }
                task.carry_out(steps).await;
                task.remember(&request);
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
        View { items: names.iter().map(|name| Item { kind: "button", name: (*name).into(), state: String::new() }).collect(), ..View::default() }
    }

    #[test]
    fn closing_is_not_a_choice_unless_the_person_said_it() {
        let view = view(&["Close", "Play"]);
        let ids = |said: &str| options(said, &view, &[]).into_iter().map(|(id, _)| id).collect::<Vec<_>>();
        assert!(!ids("not chess").contains(&"b0".to_string()) && ids("not chess").contains(&"b1".to_string()));
        assert!(ids("close the message").contains(&"b0".to_string()));
    }

    #[test]
    fn a_slider_is_not_pressed() {
        let mut view = view(&["Captions", "Volume"]);
        view.items[1].kind = "slider";
        let options = options("captions", &view, &[]);
        assert_eq!(options[0].1, "Press the button Captions");
        assert!(!options.iter().any(|(id, _)| id == "b1"));
    }

    #[test]
    fn what_to_look_for_is_the_thing_and_not_the_verb() {
        assert_eq!(thing("Click the red crown."), Some(("the red crown".into(), true)));
        assert_eq!(thing("open settings"), Some(("the settings".into(), true)));
        assert_eq!(thing("buy me a pizza"), Some(("the buy me a pizza".into(), false)));
        assert_eq!(thing("not that one"), None);
    }

    #[test]
    fn squares_are_counted_from_whites_side() {
        let board = [0.0, 0.0, 0.8, 0.8];
        let near = |a: (f64, f64), b: (f64, f64)| (a.0 - b.0).abs() < 1e-9 && (a.1 - b.1).abs() < 1e-9;
        assert!(near(middle(&board, [0, 0], false), (0.05, 0.75))); // a1, lower left
        assert!(near(middle(&board, [0, 0], true), (0.75, 0.05))); // a1, upper right for black
        assert!(near(middle(&board, [4, 3], false), (0.45, 0.45))); // e4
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
