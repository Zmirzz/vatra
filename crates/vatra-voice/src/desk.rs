//! The screen and the keyboard. Windows itself says which buttons there are, and most are pressed through the same
//! interface, so the person keeps the mouse. Everything runs on one thread, because the objects belong to it.

use std::collections::HashSet;
use std::sync::mpsc;
use std::time::{Duration, Instant};

use windows::Win32::Foundation::{HWND, LPARAM, POINT, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::System::DataExchange::{CloseClipboard, EmptyClipboard, GetClipboardData, OpenClipboard, SetClipboardData};
use windows::Win32::System::Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock};
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx};
use windows::Win32::System::Variant::{VT_BOOL, VT_I4};
use windows::Win32::System::Threading::{OpenProcess, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW};
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetThreadDpiAwarenessContext};
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::{HSTRING, Interface, PWSTR, w};

use crate::rules::{Key, Scroll};

/// The window title of Vatra's own bar, which is never what the person means.
pub const BAR_TITLE: &str = "Vatra voice control";
const MOST: usize = 220;

#[derive(Clone, Debug, PartialEq)]
pub struct Item {
    pub kind: &'static str,
    pub name: String,
    /// How it is set now: "on", "off", "selected", "open", "closed" or a slider's "40%". Empty when it has no such thing.
    pub state: String,
}

impl Item {
    /// The name, with how it is set.
    pub fn label(&self) -> String {
        if self.state.is_empty() { self.name.clone() } else { format!("{} (now {})", self.name, self.state) }
    }
}

/// What the person has in front of them.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct View {
    pub title: String,
    pub program: String,
    pub items: Vec<Item>,
}

pub struct Desk {
    automation: IUIAutomation,
    request: IUIAutomationCacheRequest,
    wanted: IUIAutomationCondition,
    window: HWND,
    elements: Vec<IUIAutomationElement>,
}

type Job = Box<dyn FnOnce(&mut Desk) + Send>;

/// The way to the desk from other threads.
#[derive(Clone)]
pub struct Hands(mpsc::Sender<Job>);

impl Hands {
    pub fn new() -> Result<Hands, String> {
        let (sender, jobs) = mpsc::channel::<Job>();
        let (ready, opened) = mpsc::channel();
        std::thread::spawn(move || {
            let mut desk = match Desk::open() {
                Ok(desk) => desk,
                Err(error) => {
                    let _ = ready.send(Err(error.message()));
                    return;
                }
            };
            let _ = ready.send(Ok(()));
            while let Ok(job) = jobs.recv() {
                job(&mut desk);
            }
        });
        opened.recv().map_err(|_| "The screen can't be read.".to_string())??;
        Ok(Hands(sender))
    }

    /// Does something at the desk. An app that hangs is given up on, not waited for.
    pub async fn at<T: Send + 'static>(&self, work: impl FnOnce(&mut Desk) -> T + Send + 'static) -> Result<T, String> {
        self.at_most(Duration::from_secs(12), work).await
    }

    /// The same for something that takes longer, such as opening a program.
    pub async fn at_most<T: Send + 'static>(&self, most: Duration, work: impl FnOnce(&mut Desk) -> T + Send + 'static) -> Result<T, String> {
        let (sender, answer) = tokio::sync::oneshot::channel();
        self.0.send(Box::new(move |desk| {
            // Nobody waits any more: it took too long or was stopped. Doing it now would be a surprise.
            if !sender.is_closed() {
                let _ = sender.send(work(desk));
            }
        })).map_err(|_| "The screen can't be read.".to_string())?;
        tokio::time::timeout(most, answer).await.map_err(|_| "This program doesn't answer.".to_string())?.map_err(|_| "This program can't be read.".to_string())
    }
}

#[allow(non_upper_case_globals)] // the names Windows gives them
fn kind_of(id: UIA_CONTROLTYPE_ID) -> Option<&'static str> {
    Some(match id {
        UIA_ButtonControlTypeId | UIA_SplitButtonControlTypeId => "button",
        UIA_HyperlinkControlTypeId => "link",
        UIA_EditControlTypeId => "field",
        UIA_ComboBoxControlTypeId => "list box",
        UIA_CheckBoxControlTypeId => "checkbox",
        UIA_RadioButtonControlTypeId => "option",
        UIA_TabItemControlTypeId => "tab",
        UIA_SliderControlTypeId => "slider",
        UIA_MenuItemControlTypeId => "menu item",
        UIA_ListItemControlTypeId | UIA_TreeItemControlTypeId | UIA_DataItemControlTypeId => "item",
        _ => return None,
    })
}

const KINDS: [UIA_CONTROLTYPE_ID; 13] = [
    UIA_ButtonControlTypeId, UIA_SplitButtonControlTypeId, UIA_HyperlinkControlTypeId, UIA_EditControlTypeId, UIA_ComboBoxControlTypeId, UIA_CheckBoxControlTypeId,
    UIA_RadioButtonControlTypeId, UIA_TabItemControlTypeId, UIA_MenuItemControlTypeId, UIA_ListItemControlTypeId, UIA_TreeItemControlTypeId, UIA_DataItemControlTypeId, UIA_SliderControlTypeId,
];

/// A property as a number, or None when the control doesn't have it.
fn cached(element: &IUIAutomationElement, property: UIA_PROPERTY_ID) -> Option<i32> {
    let value = unsafe { element.GetCachedPropertyValueEx(property, true) }.ok()?;
    match value.vt() {
        VT_I4 => i32::try_from(&value).ok(),
        VT_BOOL => bool::try_from(&value).ok().map(i32::from),
        _ => None,
    }
}

/// How a control is set now. What was read with it is enough, except for sliders, which are few.
#[allow(non_upper_case_globals)]
fn state_of(element: &IUIAutomationElement, kind: &str) -> String {
    if kind == "slider" {
        return range(element).map_or_else(|_| String::new(), |slider| slider.shown());
    }
    if let Some(on) = cached(element, UIA_ToggleToggleStatePropertyId) {
        return match ToggleState(on) { ToggleState_On => "on", ToggleState_Off => "off", _ => "partly on" }.into();
    }
    if let Some(open) = cached(element, UIA_ExpandCollapseExpandCollapseStatePropertyId) {
        match ExpandCollapseState(open) {
            ExpandCollapseState_Expanded => return "open".into(),
            ExpandCollapseState_Collapsed => return "closed".into(),
            _ => {}
        }
    }
    if cached(element, UIA_SelectionItemIsSelectedPropertyId) == Some(1) { "selected".into() } else { String::new() }
}

struct Range {
    pattern: IUIAutomationRangeValuePattern,
    now: f64,
    least: f64,
    most: f64,
}

impl Range {
    fn shown(&self) -> String {
        format!("{}%", ((self.now - self.least) / (self.most - self.least) * 100.0).round())
    }
}

fn range(element: &IUIAutomationElement) -> Result<Range, String> {
    const FAILED: &str = "This slider can't be set.";
    let read = || unsafe {
        let pattern = element.GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId)?;
        Ok::<_, windows::core::Error>(Range { now: pattern.CurrentValue()?, least: pattern.CurrentMinimum()?, most: pattern.CurrentMaximum()?, pattern })
    };
    read().ok().filter(|range| range.now.is_finite() && range.most > range.least).ok_or_else(|| FAILED.into())
}

/// The number on the slider that was meant. "40" is a percentage when the slider doesn't go that far.
fn on_scale(number: f64, percent: bool, least: f64, most: f64) -> Option<f64> {
    if !percent && (least..=most).contains(&number) {
        return Some(number);
    }
    (0.0..=100.0).contains(&number).then(|| least + (most - least) * number / 100.0)
}

/// Only the letters of a name, so a counter in it may go on counting.
fn letters(name: &str) -> String {
    name.chars().filter(|c| c.is_alphabetic()).collect()
}

/// What came of asking a program to press something. None: it doesn't know this way, so another one may be tried.
fn pressed(result: windows::core::Result<()>) -> Option<Result<(), String>> {
    const NOT_THIS_WAY: [u32; 3] = [UIA_E_NOTSUPPORTED, UIA_E_INVALIDOPERATION, 0x8000_4001];
    match result.map_err(|error| error.code().0 as u32) {
        Ok(()) => Some(Ok(())),
        Err(code) if NOT_THIS_WAY.contains(&code) => None,
        // It took the press but is busy with it, or the button went away with it. Pressing again would do it twice.
        Err(UIA_E_TIMEOUT | UIA_E_ELEMENTNOTAVAILABLE) => Some(Ok(())),
        Err(_) => Some(Err("This program didn't take the press.".into())),
    }
}

fn title_of(window: HWND) -> String {
    let mut text = [0u16; 512];
    let length = unsafe { GetWindowTextW(window, &mut text) };
    String::from_utf16_lossy(&text[..length.max(0) as usize])
}

fn program_of(window: HWND) -> String {
    unsafe {
        let mut process = 0u32;
        GetWindowThreadProcessId(window, Some(&mut process));
        let Ok(handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, process) else { return String::new() };
        let mut path = [0u16; 1024];
        let mut length = path.len() as u32;
        let named = QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, PWSTR(path.as_mut_ptr()), &mut length);
        let _ = windows::Win32::Foundation::CloseHandle(handle);
        if named.is_err() {
            return String::new();
        }
        String::from_utf16_lossy(&path[..length as usize]).rsplit('\\').next().unwrap_or_default().to_lowercase()
    }
}

impl Desk {
    fn open() -> windows::core::Result<Desk> {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
            SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            let automation: IUIAutomation = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)?;
            if let Ok(newer) = automation.cast::<IUIAutomation2>() {
                let _ = newer.SetConnectionTimeout(3000);
                let _ = newer.SetTransactionTimeout(6000);
            }
            let request = automation.CreateCacheRequest()?;
            for property in [UIA_NamePropertyId, UIA_ControlTypePropertyId, UIA_BoundingRectanglePropertyId, UIA_IsEnabledPropertyId, UIA_HelpTextPropertyId, UIA_ToggleToggleStatePropertyId, UIA_ExpandCollapseExpandCollapseStatePropertyId, UIA_SelectionItemIsSelectedPropertyId] {
                request.AddProperty(property)?;
            }
            let kinds: Vec<Option<IUIAutomationCondition>> = KINDS
                .iter()
                .map(|kind| automation.CreatePropertyCondition(UIA_ControlTypePropertyId, &(kind.0).into()).map(Some))
                .collect::<Result<_, _>>()?;
            let any = automation.CreateOrConditionFromNativeArray(&kinds)?;
            let visible = automation.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &false.into())?;
            let wanted = automation.CreateAndCondition(&any, &visible)?;
            Ok(Desk { automation, request, wanted, window: HWND::default(), elements: Vec::new() })
        }
    }

    /// The window in front, or the one under Vatra's own bar.
    fn front() -> HWND {
        // Lets a test work in its own window while the person goes on with theirs.
        #[cfg(debug_assertions)]
        if let Ok(title) = std::env::var("VATRA_VOICE_WINDOW") {
            return Self::titled(&title).unwrap_or_default();
        }
        unsafe {
            let mut window = GetForegroundWindow();
            while !window.is_invalid() && (title_of(window) == BAR_TITLE || !IsWindowVisible(window).as_bool()) {
                window = GetWindow(window, GW_HWNDNEXT).unwrap_or_default();
            }
            window
        }
    }

    pub fn read(&mut self) -> Result<View, String> {
        self.read_window(Self::front())
    }

    fn titled(title: &str) -> Option<HWND> {
        unsafe {
            let mut window = GetTopWindow(None).unwrap_or_default();
            while !window.is_invalid() {
                if IsWindowVisible(window).as_bool() && title_of(window).contains(title) {
                    return Some(window);
                }
                window = GetWindow(window, GW_HWNDNEXT).unwrap_or_default();
            }
        }
        None
    }

    /// The names on the screen, without disturbing a request that is going on: it still means the controls it read.
    pub fn names(&mut self) -> Vec<String> {
        let (window, elements) = (self.window, std::mem::take(&mut self.elements));
        let names = self.read().map(|view| view.items.into_iter().map(|item| item.name).collect()).unwrap_or_default();
        (self.window, self.elements) = (window, elements);
        names
    }

    /// Reads one window by its title, wherever it is. For tests.
    pub fn read_titled(&mut self, title: &str) -> Result<View, String> {
        self.read_window(Self::titled(title).ok_or_else(|| format!("no window is called {title}"))?)
    }

    fn read_window(&mut self, window: HWND) -> Result<View, String> {
        self.window = window;
        self.elements.clear();
        if window.is_invalid() {
            return Ok(View::default());
        }
        let mut view = View { title: title_of(window), program: program_of(window), items: Vec::new() };
        // A browser describes its page only once somebody asks, so the first answer can be nearly empty.
        for attempt in 0..3 {
            self.collect(&mut view)?;
            if view.items.len() >= 12 || attempt == 2 {
                break;
            }
            std::thread::sleep(Duration::from_millis(350));
        }
        Ok(view)
    }

    fn collect(&mut self, view: &mut View) -> Result<(), String> {
        view.items.clear();
        self.elements.clear();
        let mut bounds = RECT::default();
        let found = unsafe {
            let _ = GetWindowRect(self.window, &mut bounds);
            let root = self.automation.ElementFromHandle(self.window).map_err(|_| "This program can't be read.")?;
            root.FindAllBuildCache(TreeScope_Descendants, &self.wanted, &self.request).map_err(|_| "This program doesn't answer.")?
        };
        let mut seen = HashSet::new();
        for index in 0..unsafe { found.Length() }.unwrap_or(0) {
            let Ok(element) = (unsafe { found.GetElement(index) }) else { continue };
            let (Ok(id), Ok(area)) = (unsafe { element.CachedControlType() }, unsafe { element.CachedBoundingRectangle() }) else { continue };
            let Some(kind) = kind_of(id) else { continue };
            if area.right - area.left < 4 || area.bottom - area.top < 4 || area.top >= bounds.bottom || area.bottom <= bounds.top || area.left >= bounds.right || area.right <= bounds.left {
                continue;
            }
            if !unsafe { element.CachedIsEnabled() }.is_ok_and(|on| on.as_bool()) {
                continue;
            }
            let mut name = unsafe { element.CachedName() }.map(|name| name.to_string()).unwrap_or_default();
            if name.trim().is_empty() {
                name = unsafe { element.CachedHelpText() }.map(|text| text.to_string()).unwrap_or_default();
            }
            let name: String = name.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(80).collect();
            if !name.chars().any(char::is_alphanumeric) || !seen.insert((name.clone(), area.top / 8, area.left / 8)) {
                continue;
            }
            view.items.push(Item { kind, name, state: state_of(&element, kind) });
            self.elements.push(element);
            if self.elements.len() == MOST {
                break;
            }
        }
        Ok(())
    }

    fn element(&self, index: usize) -> Result<IUIAutomationElement, String> {
        self.elements.get(index).cloned().ok_or_else(|| "That is no longer on the screen.".to_string())
    }

    /// The control, if it still is what was read: a page can put something else in its place while the AI thinks or a
    /// question waits.
    fn fresh(&self, index: usize) -> Result<IUIAutomationElement, String> {
        let element = self.element(index)?;
        let name = unsafe { element.CurrentName() }.map_err(|_| "That is no longer on the screen.")?;
        if unsafe { element.CachedName() }.is_ok_and(|before| letters(&before.to_string()) != letters(&name.to_string())) {
            return Err("The screen changed, so nothing was pressed. Say it again.".into());
        }
        if !unsafe { element.CurrentIsEnabled() }.is_ok_and(|on| on.as_bool()) {
            return Err("That can't be pressed right now.".into());
        }
        Ok(element)
    }

    /// Presses a control the way a screen reader does; the mouse is only used when the program offers no other way.
    pub fn press(&mut self, index: usize) -> Result<(), String> {
        let element = self.fresh(index)?;
        unsafe {
            // A click in the middle of a slider would set it to half.
            if [UIA_EditControlTypeId, UIA_SliderControlTypeId].iter().any(|kind| element.CachedControlType() == Ok(*kind)) {
                return element.SetFocus().map_err(|error| error.message());
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId) && let Some(done) = pressed(pattern.Invoke()) {
                return done;
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId) && let Some(done) = pressed(pattern.Toggle()) {
                return done;
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) && let Some(done) = pressed(pattern.Select()) {
                return done;
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId) {
                let open = pattern.CurrentExpandCollapseState() == Ok(ExpandCollapseState_Expanded);
                if let Some(done) = pressed(if open { pattern.Collapse() } else { pattern.Expand() }) {
                    return done;
                }
            }
        }
        self.click(&element)
    }

    /// Sets a slider and says where it is afterwards.
    pub fn set(&mut self, index: usize, number: f64, percent: bool) -> Result<String, String> {
        let element = self.fresh(index)?;
        let slider = range(&element)?;
        let goal = on_scale(number, percent, slider.least, slider.most).ok_or("This slider doesn't go that far.")?;
        unsafe { slider.pattern.SetValue(goal) }.map_err(|_| "This slider can't be set.")?;
        std::thread::sleep(Duration::from_millis(120));
        Ok(range(&element)?.shown())
    }

    fn click(&self, element: &IUIAutomationElement) -> Result<(), String> {
        let spot = Self::middle(element)?;
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            return Err("a test would click with the mouse".into());
        }
        unsafe {
            if GetAncestor(WindowFromPoint(spot), GA_ROOT) != GetAncestor(self.window, GA_ROOT) {
                return Err("Another window is in the way.".into());
            }
            let mut before = POINT::default();
            let _ = GetCursorPos(&mut before);
            SetCursorPos(spot.x, spot.y).map_err(|error| error.message())?;
            let button = |flags| INPUT { r#type: INPUT_MOUSE, Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: flags, ..Default::default() } } };
            SendInput(&[button(MOUSEEVENTF_LEFTDOWN), button(MOUSEEVENTF_LEFTUP)], size_of::<INPUT>() as i32);
            std::thread::sleep(Duration::from_millis(40));
            let _ = SetCursorPos(before.x, before.y);
        }
        Ok(())
    }

    fn middle(element: &IUIAutomationElement) -> Result<POINT, String> {
        let area = unsafe { element.CurrentBoundingRectangle() }.map_err(|_| "That is no longer on the screen.")?;
        if area.right <= area.left || area.bottom <= area.top {
            return Err("That is no longer on the screen.".into());
        }
        Ok(POINT { x: (area.left + area.right) / 2, y: (area.top + area.bottom) / 2 })
    }

    /// Moves the mouse onto a control to show where it is, without pressing it.
    pub fn point(&mut self, index: usize) -> Result<(), String> {
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            return Self::middle(&self.element(index)?).map(|_| ());
        }
        let spot = Self::middle(&self.element(index)?)?;
        unsafe { SetCursorPos(spot.x, spot.y) }.map_err(|error| error.message())
    }

    /// Puts words into a field and goes there with the keyboard.
    pub fn fill(&mut self, index: usize, words: &str) -> Result<(), String> {
        let element = self.element(index)?;
        unsafe {
            element.SetFocus().map_err(|error| error.message())?;
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
                // What is in a password field is never read.
                let secret = !element.CurrentIsPassword().is_ok_and(|secret| !secret.as_bool());
                let value = || if secret { None } else { pattern.CurrentValue().ok().map(|value| value.to_string()) };
                let before = value();
                if pattern.SetValue(&words.into()).is_ok() {
                    // Some fields say yes and keep what they had. Those get the words from the keyboard.
                    let after = value();
                    if after.is_none() || after != before || after.as_deref() == Some(words) {
                        return Ok(());
                    }
                }
            }
        }
        self.keys(Key::SelectAll)?;
        self.write(words)
    }

    /// The person may have switched to something else while the AI was thinking. Then nothing is typed there.
    fn still_in_front(&self) -> Result<(), String> {
        // The real one in front, also in a test: keys go there and nowhere else.
        if !self.window.is_invalid() && unsafe { GetForegroundWindow() } != self.window {
            return Err("Another window came to the front, so nothing was typed.".into());
        }
        Ok(())
    }

    pub fn write(&mut self, words: &str) -> Result<(), String> {
        self.still_in_front()?;
        let inputs: Vec<INPUT> = words.encode_utf16().flat_map(|unit| [key_input(VIRTUAL_KEY(0), unit, KEYEVENTF_UNICODE), key_input(VIRTUAL_KEY(0), unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]).collect();
        for part in inputs.chunks(64) {
            if unsafe { SendInput(part, size_of::<INPUT>() as i32) } as usize != part.len() {
                return Err("Windows didn't allow typing here.".into());
            }
            std::thread::sleep(Duration::from_millis(8));
        }
        Ok(())
    }

    pub fn keys(&mut self, key: Key) -> Result<(), String> {
        let media = matches!(key, Key::PlayPause | Key::NextTrack | Key::Mute | Key::VolumeUp | Key::VolumeDown);
        if !media {
            self.still_in_front()?;
        }
        let chord: &[VIRTUAL_KEY] = match key {
            Key::Enter => &[VK_RETURN],
            Key::Escape => &[VK_ESCAPE],
            Key::Tab => &[VK_TAB],
            Key::Space => &[VK_SPACE],
            Key::Backspace => &[VK_BACK],
            Key::Delete => &[VK_DELETE],
            Key::Up => &[VK_UP],
            Key::Down => &[VK_DOWN],
            Key::Left => &[VK_LEFT],
            Key::Right => &[VK_RIGHT],
            Key::Back => &[VK_MENU, VK_LEFT],
            Key::Forward => &[VK_MENU, VK_RIGHT],
            Key::Refresh => &[VK_F5],
            Key::NewTab => &[VK_CONTROL, VK_T],
            Key::Copy => &[VK_CONTROL, VK_C],
            Key::Paste => &[VK_CONTROL, VK_V],
            Key::Undo => &[VK_CONTROL, VK_Z],
            Key::Redo => &[VK_CONTROL, VK_Y],
            Key::SelectAll => &[VK_CONTROL, VK_A],
            Key::Save => &[VK_CONTROL, VK_S],
            Key::PlayPause => &[VK_MEDIA_PLAY_PAUSE],
            Key::NextTrack => &[VK_MEDIA_NEXT_TRACK],
            Key::Mute => &[VK_VOLUME_MUTE],
            Key::VolumeUp => &[VK_VOLUME_UP; 4],
            Key::VolumeDown => &[VK_VOLUME_DOWN; 4],
        };
        if media {
            return chord.iter().try_for_each(|key| chord_down_up(&[*key]));
        }
        chord_down_up(chord)
    }

    pub fn scroll(&mut self, way: Scroll) -> Result<(), String> {
        let turned = unsafe {
            self.automation
                .ElementFromHandle(self.window)
                .and_then(|root| root.FindAll(TreeScope_Descendants, &self.automation.CreatePropertyCondition(UIA_ScrollVerticallyScrollablePropertyId, &true.into())?))
                .ok()
                .and_then(|areas| {
                    let largest = (0..areas.Length().ok()?).filter_map(|i| areas.GetElement(i).ok()).max_by_key(|e| e.CurrentBoundingRectangle().map_or(0, |r| i64::from(r.right - r.left) * i64::from(r.bottom - r.top)))?;
                    largest.GetCurrentPatternAs::<IUIAutomationScrollPattern>(UIA_ScrollPatternId).ok()
                })
                .is_some_and(|pattern| match way {
                    Scroll::Down => pattern.Scroll(ScrollAmount_NoAmount, ScrollAmount_LargeIncrement).is_ok(),
                    Scroll::Up => pattern.Scroll(ScrollAmount_NoAmount, ScrollAmount_LargeDecrement).is_ok(),
                    Scroll::Top => pattern.SetScrollPercent(UIA_ScrollPatternNoScroll, 0.0).is_ok(),
                    Scroll::Bottom => pattern.SetScrollPercent(UIA_ScrollPatternNoScroll, 100.0).is_ok(),
                })
        };
        if turned {
            return Ok(());
        }
        self.still_in_front()?;
        chord_down_up(match way {
            Scroll::Down => &[VK_NEXT],
            Scroll::Up => &[VK_PRIOR],
            Scroll::Top => &[VK_CONTROL, VK_HOME],
            Scroll::Bottom => &[VK_CONTROL, VK_END],
        })
    }

    pub fn close_tab(&mut self) -> Result<(), String> {
        self.still_in_front()?;
        chord_down_up(&[VK_CONTROL, VK_W])
    }

    /// Asks the window to close, so it can still say that something isn't saved.
    pub fn close_window(&mut self) -> Result<(), String> {
        unsafe { PostMessageW(Some(self.window), WM_CLOSE, WPARAM(0), LPARAM(0)) }.map_err(|error| error.message())
    }

    pub fn show(&mut self, large: bool) {
        unsafe {
            let _ = ShowWindowAsync(self.window, if large { SW_MAXIMIZE } else { SW_MINIMIZE });
        }
    }

    /// Opens a site or a program from the Start menu with what Windows uses for it.
    pub fn launch(&mut self, target: &str) -> Result<(), String> {
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            return Err(format!("a test opens nothing: {target}"));
        }
        let done = unsafe { ShellExecuteW(None, w!("open"), &HSTRING::from(target), None, None, SW_SHOWNORMAL) };
        if done.0 as isize > 32 { Ok(()) } else { Err("Windows couldn't open it.".into()) }
    }

    /// Reads again until something is different from `before`, or the time is up. The page may still be loading.
    pub fn after(&mut self, before: &View, most: Duration) -> Result<(View, bool), String> {
        let end = Instant::now() + most;
        loop {
            std::thread::sleep(Duration::from_millis(300));
            let view = self.read()?;
            let changed = view != *before;
            if changed || Instant::now() >= end {
                return Ok((view, changed));
            }
        }
    }
}

/// A picture of a window as the eyes want it, and where it is on the screen.
#[derive(Clone)]
pub struct Picture {
    /// A BMP file, 1280 pixels wide at most.
    pub file: Vec<u8>,
    pub width: i32,
    pub height: i32,
    area: RECT,
}

impl Picture {
    /// The place on the screen of a point from 0 to 1 across and down.
    pub fn spot(&self, x: f64, y: f64) -> (i32, i32) {
        let along = |from: i32, to: i32, part: f64| from + ((to - from) as f64 * part) as i32;
        (along(self.area.left, self.area.right, x), along(self.area.top, self.area.bottom, y))
    }

    /// How bright a point is, from 0 to 255.
    pub fn light(&self, x: f64, y: f64) -> u8 {
        let (column, line) = ((x * f64::from(self.width)) as i32, (y * f64::from(self.height)) as i32);
        let row = (self.width as usize * 3).next_multiple_of(4);
        // BMP keeps the lowest line first.
        let at = 54 + (self.height - 1 - line.clamp(0, self.height - 1)) as usize * row + column.clamp(0, self.width - 1) as usize * 3;
        self.file.get(at..at + 3).map_or(0, |bgr| ((u32::from(bgr[0]) + u32::from(bgr[1]) * 6 + u32::from(bgr[2]) * 3) / 10) as u8)
    }

    /// Whether something visible differs. A blinking cursor or a clock doesn't count.
    pub fn differs(&self, other: &Picture) -> bool {
        if (self.width, self.height) != (other.width, other.height) {
            return true;
        }
        let changed = (0..60 * 40).filter(|n| {
            let (x, y) = (f64::from(n % 60) / 60.0 + 0.008, f64::from(n / 60) / 40.0 + 0.012);
            self.light(x, y).abs_diff(other.light(x, y)) > 24
        });
        changed.count() >= 6
    }
}

impl Picture {
    /// Whether two places are the same one, give or take the size of a small button.
    pub fn close(&self, a: (i32, i32), b: (i32, i32)) -> bool {
        a.0.abs_diff(b.0) as i32 <= (self.area.right - self.area.left) / 64 && a.1.abs_diff(b.1) as i32 <= (self.area.bottom - self.area.top) / 64
    }

    /// Whether a place still looks as it did. A little movement is fine; another page or another window position isn't.
    pub fn same_at(&self, other: &Picture, spot: (i32, i32)) -> bool {
        if self.area != other.area || (self.width, self.height) != (other.width, other.height) {
            return false;
        }
        let along = |at: i32, from: i32, to: i32| f64::from(at - from) / f64::from(to - from);
        let (x, y) = (along(spot.0, self.area.left, self.area.right), along(spot.1, self.area.top, self.area.bottom));
        let changed = (0..20 * 20).filter(|n| {
            let (x, y) = (x + f64::from(n % 20 - 10) * 0.003, y + f64::from(n / 20 - 10) * 0.003);
            self.light(x, y).abs_diff(other.light(x, y)) > 24
        });
        changed.count() <= 120
    }
}

impl Desk {
    /// The window that was read last, as it looks now.
    pub fn picture(&mut self) -> Result<Picture, String> {
        self.picture_near(None)
    }

    /// A closer look at the half of the window around a place.
    pub fn detail(&mut self, spot: (i32, i32)) -> Result<Picture, String> {
        self.picture_near(Some(spot))
    }

    fn picture_near(&mut self, near: Option<(i32, i32)>) -> Result<Picture, String> {
        const FAILED: &str = "The screen can't be seen.";
        unsafe {
            let mut area = RECT::default();
            GetWindowRect(self.window, &mut area).map_err(|_| FAILED)?;
            // A maximized window reaches a little over the edges of its screen.
            let mut screen = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
            if GetMonitorInfoW(MonitorFromWindow(self.window, MONITOR_DEFAULTTONEAREST), &mut screen).as_bool() {
                let edge = screen.rcMonitor;
                area = RECT { left: area.left.max(edge.left), top: area.top.max(edge.top), right: area.right.min(edge.right), bottom: area.bottom.min(edge.bottom) };
            }
            let (wide, high) = (area.right - area.left, area.bottom - area.top);
            if wide < 40 || high < 40 {
                return Err(FAILED.into());
            }
            let (mut wide, mut high) = (wide, high);
            if let Some(spot) = near {
                (wide, high) = (wide / 2, high / 2);
                area.left = (spot.0 - wide / 2).clamp(area.left, area.right - wide);
                area.top = (spot.1 - high / 2).clamp(area.top, area.bottom - high);
                (area.right, area.bottom) = (area.left + wide, area.top + high);
            }
            let width = if near.is_some() { 1024 } else { wide.min(1280) };
            let height = high * width / wide;
            let from = GetDC(None);
            // A test looks at its own window, which the person's windows may cover.
            #[cfg(debug_assertions)]
            let (covered, from, (left, top)) = if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
                let mut whole = RECT::default();
                let _ = GetWindowRect(self.window, &mut whole);
                let own = CreateCompatibleDC(Some(from));
                SelectObject(own, CreateCompatibleBitmap(from, whole.right - whole.left, whole.bottom - whole.top).into());
                let _ = windows::Win32::Storage::Xps::PrintWindow(self.window, own, windows::Win32::Storage::Xps::PRINT_WINDOW_FLAGS(2));
                (true, own, (area.left - whole.left, area.top - whole.top))
            } else {
                (false, from, (area.left, area.top))
            };
            #[cfg(not(debug_assertions))]
            let (covered, (left, top)) = (false, (area.left, area.top));
            let to = CreateCompatibleDC(Some(from));
            let bitmap = CreateCompatibleBitmap(from, width, height);
            let before = SelectObject(to, bitmap.into());
            SetStretchBltMode(to, HALFTONE);
            let copied = StretchBlt(to, 0, 0, width, height, Some(from), left, top, wide, high, SRCCOPY).as_bool();
            SelectObject(to, before);
            let size = (width as usize * 3).next_multiple_of(4) * height as usize;
            let mut info = BITMAPINFO { bmiHeader: BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: width, biHeight: height, biPlanes: 1, biBitCount: 24, ..Default::default() }, ..Default::default() };
            let mut pixels = vec![0u8; size];
            let lines = GetDIBits(to, bitmap, 0, height as u32, Some(pixels.as_mut_ptr().cast()), &mut info, DIB_RGB_COLORS);
            let _ = DeleteObject(bitmap.into());
            let _ = DeleteDC(to);
            if covered { let _ = DeleteDC(from); } else { ReleaseDC(None, from); }
            if !copied || lines == 0 {
                return Err(FAILED.into());
            }
            let mut file = Vec::with_capacity(54 + size);
            file.extend_from_slice(b"BM");
            for number in [54 + size as u32, 0, 54, 40, width as u32, height as u32, 1 | 24 << 16, 0, size as u32, 2835, 2835, 0, 0] {
                file.extend_from_slice(&number.to_le_bytes());
            }
            file.extend_from_slice(&pixels);
            Ok(Picture { file, width, height, area })
        }
    }

    /// What Windows calls the thing at a place, so the rules for buttons hold for things that were only seen.
    pub fn name_at(&mut self, spot: (i32, i32)) -> String {
        unsafe { self.automation.ElementFromPoint(POINT { x: spot.0, y: spot.1 }).and_then(|element| element.CurrentName()) }.map(|name| name.to_string().chars().take(80).collect()).unwrap_or_default()
    }

    /// Clicks places one after another with the real mouse, and puts it back.
    pub fn click_spots(&mut self, spots: &[(i32, i32)]) -> Result<(), String> {
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            let mut area = RECT::default();
            let _ = unsafe { GetWindowRect(self.window, &mut area) };
            return Err(format!("a test would click {:?}", spots.iter().map(|(x, y)| (x - area.left, y - area.top)).collect::<Vec<_>>()));
        }
        self.still_in_front()?;
        unsafe {
            let mut before = POINT::default();
            let _ = GetCursorPos(&mut before);
            for (index, spot) in spots.iter().enumerate() {
                if index > 0 {
                    std::thread::sleep(Duration::from_millis(180));
                }
                if GetAncestor(WindowFromPoint(POINT { x: spot.0, y: spot.1 }), GA_ROOT) != GetAncestor(self.window, GA_ROOT) {
                    return Err("Another window is in the way.".into());
                }
                SetCursorPos(spot.0, spot.1).map_err(|error| error.message())?;
                std::thread::sleep(Duration::from_millis(30));
                let button = |flags| INPUT { r#type: INPUT_MOUSE, Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: flags, ..Default::default() } } };
                SendInput(&[button(MOUSEEVENTF_LEFTDOWN)], size_of::<INPUT>() as i32);
                std::thread::sleep(Duration::from_millis(35));
                SendInput(&[button(MOUSEEVENTF_LEFTUP)], size_of::<INPUT>() as i32);
            }
            std::thread::sleep(Duration::from_millis(40));
            let _ = SetCursorPos(before.x, before.y);
        }
        Ok(())
    }

    /// Moves the mouse to a place without pressing.
    pub fn point_spot(&mut self, spot: (i32, i32)) -> Result<(), String> {
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            return Ok(());
        }
        unsafe { SetCursorPos(spot.0, spot.1) }.map_err(|error| error.message())
    }

    /// The window in front right now, to tell a new one from it later.
    pub fn in_front(&self) -> isize {
        Self::front().0 as isize
    }

    /// Opens an empty document and waits for its window, so nothing lands in one the person already has open.
    pub fn new_document(&mut self, word: bool) -> Result<(), String> {
        let before = self.in_front();
        let program = if word { "winword.exe" } else { "notepad.exe" };
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            return Ok(());
        }
        let done = unsafe { ShellExecuteW(None, w!("open"), &HSTRING::from(program), &HSTRING::from(if word { "/w" } else { "" }), None, SW_SHOWNORMAL) };
        if done.0 as isize <= 32 {
            return Err(if word { "Word isn't installed on this computer.".into() } else { "Notepad couldn't be opened.".into() });
        }
        let end = Instant::now() + Duration::from_secs(25);
        while Instant::now() < end {
            std::thread::sleep(Duration::from_millis(300));
            let window = Self::front();
            if program_of(window) == program && (window.0 as isize != before || !word) {
                self.window = window;
                // The window comes before it can take text.
                std::thread::sleep(Duration::from_millis(1200));
                return if word { self.still_in_front() } else { chord_down_up(&[VK_CONTROL, VK_N]).map(|()| std::thread::sleep(Duration::from_millis(400))) };
            }
        }
        Err("The empty document didn't open in time.".into())
    }

    /// Puts a longer text where the cursor is, through the clipboard, whose own text comes back afterwards.
    pub fn paste(&mut self, text: &str) -> Result<(), String> {
        #[cfg(debug_assertions)]
        if std::env::var_os("VATRA_VOICE_WINDOW").is_some() {
            return std::fs::write(std::env::temp_dir().join("vatra-voice-paste.txt"), text).map_err(|error| error.to_string());
        }
        self.still_in_front()?;
        let before = clipboard_text();
        set_clipboard(text)?;
        let done = chord_down_up(&[VK_CONTROL, VK_V]);
        std::thread::sleep(Duration::from_millis(900));
        if let Some(before) = before {
            let _ = set_clipboard(&before);
        }
        done
    }
}

/// The languages this person types in, besides English, by the names the speech model knows them, with their codes.
pub fn languages() -> Vec<(&'static str, &'static str)> {
    const NAMES: [(u16, &str, &str); 29] = [
        (0x01, "Arabic", "ar"), (0x04, "Chinese", "zh"), (0x05, "Czech", "cs"), (0x06, "Danish", "da"), (0x07, "German", "de"), (0x08, "Greek", "el"), (0x0a, "Spanish", "es"), (0x0b, "Finnish", "fi"), (0x0c, "French", "fr"), (0x0e, "Hungarian", "hu"),
        (0x10, "Italian", "it"), (0x11, "Japanese", "ja"), (0x12, "Korean", "ko"), (0x13, "Dutch", "nl"), (0x15, "Polish", "pl"), (0x16, "Portuguese", "pt"), (0x18, "Romanian", "ro"), (0x19, "Russian", "ru"), (0x1d, "Swedish", "sv"), (0x1e, "Thai", "th"),
        (0x1f, "Turkish", "tr"), (0x21, "Indonesian", "id"), (0x29, "Persian", "fa"), (0x2a, "Vietnamese", "vi"), (0x2f, "Macedonian", "mk"), (0x39, "Hindi", "hi"), (0x3e, "Malay", "ms"), (0x64, "Filipino", "tl"), (0x04 | 0x400, "Cantonese", "zh"),
    ];
    let mut layouts = [HKL::default(); 16];
    let count = unsafe { GetKeyboardLayoutList(Some(&mut layouts)) }.max(0) as usize;
    let mut found = Vec::new();
    for layout in &layouts[..count.min(layouts.len())] {
        // The low half is the language; its low ten bits are the language without the country.
        let language = (layout.0 as usize & 0x3ff) as u16;
        if let Some((_, name, code)) = NAMES.iter().find(|(id, ..)| *id == language) && !found.contains(&(*name, *code)) {
            found.push((*name, *code));
        }
    }
    found
}

const UNICODE_TEXT: u32 = 13;

fn clipboard_text() -> Option<String> {
    unsafe {
        OpenClipboard(None).ok()?;
        let text = GetClipboardData(UNICODE_TEXT).ok().and_then(|handle| {
            let memory = windows::Win32::Foundation::HGLOBAL(handle.0);
            let start = GlobalLock(memory).cast::<u16>();
            if start.is_null() {
                return None;
            }
            let most = GlobalSize(memory) / 2;
            let units = std::slice::from_raw_parts(start, most);
            let text = String::from_utf16_lossy(&units[..units.iter().position(|unit| *unit == 0).unwrap_or(most)]);
            let _ = GlobalUnlock(memory);
            Some(text)
        });
        let _ = CloseClipboard();
        text
    }
}

fn set_clipboard(text: &str) -> Result<(), String> {
    const FAILED: &str = "The clipboard is busy. Try again.";
    let units: Vec<u16> = text.replace("\r\n", "\n").replace('\n', "\r\n").encode_utf16().chain(Some(0)).collect();
    unsafe {
        let memory = GlobalAlloc(GMEM_MOVEABLE, units.len() * 2).map_err(|_| FAILED)?;
        let start = GlobalLock(memory).cast::<u16>();
        if start.is_null() {
            return Err(FAILED.into());
        }
        std::ptr::copy_nonoverlapping(units.as_ptr(), start, units.len());
        let _ = GlobalUnlock(memory);
        OpenClipboard(None).map_err(|_| FAILED)?;
        let done = EmptyClipboard().and_then(|()| SetClipboardData(UNICODE_TEXT, Some(windows::Win32::Foundation::HANDLE(memory.0))));
        let _ = CloseClipboard();
        done.map(|_| ()).map_err(|_| FAILED.into())
    }
}

fn key_input(key: VIRTUAL_KEY, unit: u16, flags: KEYBD_EVENT_FLAGS) -> INPUT {
    INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: key, wScan: unit, dwFlags: flags, time: 0, dwExtraInfo: 0 } } }
}

fn chord_down_up(keys: &[VIRTUAL_KEY]) -> Result<(), String> {
    let down = keys.iter().map(|key| key_input(*key, 0, KEYBD_EVENT_FLAGS(0)));
    let up = keys.iter().rev().map(|key| key_input(*key, 0, KEYEVENTF_KEYUP));
    let inputs: Vec<INPUT> = down.chain(up).collect();
    if unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) } as usize == inputs.len() {
        return Ok(());
    }
    // Only some of it arrived. A key that stays down would change everything typed after it.
    unsafe { SendInput(&inputs[keys.len()..], size_of::<INPUT>() as i32) };
    Err("Windows didn't allow pressing keys here.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_press_that_may_have_worked_is_never_repeated() {
        let failed = |code: u32| pressed(Err(windows::core::Error::from_hresult(windows::core::HRESULT(code as i32))));
        assert_eq!(failed(UIA_E_NOTSUPPORTED), None);
        assert_eq!(failed(UIA_E_TIMEOUT), Some(Ok(())));
        assert_eq!(failed(UIA_E_ELEMENTNOTAVAILABLE), Some(Ok(())));
        assert!(failed(0x8000_4005).is_some_and(|done| done.is_err()));
    }

    #[test]
    fn a_number_fits_the_slider() {
        assert_eq!(on_scale(40.0, true, 0.0, 10.0), Some(4.0));
        assert_eq!(on_scale(4.0, false, 0.0, 10.0), Some(4.0));
        assert_eq!(on_scale(40.0, false, 0.0, 1.0), Some(0.4));
        assert_eq!(on_scale(400.0, true, 0.0, 10.0), None);
    }

    #[test]
    fn a_counter_may_go_on_but_another_button_may_not() {
        assert_eq!(letters("Inbox (4)"), letters("Inbox (5)"));
        assert_ne!(letters("Play"), letters("Pause"));
    }

    #[tokio::test]
    async fn what_nobody_waits_for_is_not_done_later() {
        let (sender, jobs) = mpsc::channel::<Job>();
        let hands = Hands(sender);
        let late = hands.at_most(Duration::from_millis(20), |_| panic!("done although it was given up on")).await;
        assert!(late.is_err_and(|_: String| true));
        let job = jobs.recv().unwrap();
        let mut desk = Desk::open().unwrap();
        job(&mut desk);
    }
}
