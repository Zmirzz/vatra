//! The screen and the keyboard. Windows itself says which buttons there are, and most are pressed through the same
//! interface, so the person keeps the mouse. Everything runs on one thread, because the objects belong to it.

use std::collections::HashSet;
use std::sync::mpsc;
use std::time::{Duration, Instant};

use windows::Win32::Foundation::{HWND, LPARAM, POINT, RECT, WPARAM};
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx};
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
        let (sender, answer) = tokio::sync::oneshot::channel();
        self.0.send(Box::new(move |desk| { let _ = sender.send(work(desk)); })).map_err(|_| "The screen can't be read.".to_string())?;
        tokio::time::timeout(Duration::from_secs(12), answer).await.map_err(|_| "This program doesn't answer.".to_string())?.map_err(|_| "This program can't be read.".to_string())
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
        UIA_MenuItemControlTypeId => "menu item",
        UIA_ListItemControlTypeId | UIA_TreeItemControlTypeId | UIA_DataItemControlTypeId => "item",
        _ => return None,
    })
}

const KINDS: [UIA_CONTROLTYPE_ID; 12] = [
    UIA_ButtonControlTypeId, UIA_SplitButtonControlTypeId, UIA_HyperlinkControlTypeId, UIA_EditControlTypeId, UIA_ComboBoxControlTypeId, UIA_CheckBoxControlTypeId,
    UIA_RadioButtonControlTypeId, UIA_TabItemControlTypeId, UIA_MenuItemControlTypeId, UIA_ListItemControlTypeId, UIA_TreeItemControlTypeId, UIA_DataItemControlTypeId,
];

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
            for property in [UIA_NamePropertyId, UIA_ControlTypePropertyId, UIA_BoundingRectanglePropertyId, UIA_IsEnabledPropertyId, UIA_HelpTextPropertyId] {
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
            view.items.push(Item { kind, name });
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

    /// Presses a control the way a screen reader does; the mouse is only used when the program offers no other way.
    pub fn press(&mut self, index: usize) -> Result<(), String> {
        let element = self.element(index)?;
        unsafe {
            if element.CachedControlType() == Ok(UIA_EditControlTypeId) {
                return element.SetFocus().map_err(|error| error.message());
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId) && pattern.Invoke().is_ok() {
                return Ok(());
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId) && pattern.Toggle().is_ok() {
                return Ok(());
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) && pattern.Select().is_ok() {
                return Ok(());
            }
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId) && pattern.Expand().is_ok() {
                return Ok(());
            }
        }
        self.click(&element)
    }

    fn click(&self, element: &IUIAutomationElement) -> Result<(), String> {
        let spot = Self::middle(element)?;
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
            if let Ok(pattern) = element.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) && pattern.SetValue(&words.into()).is_ok() {
                return Ok(());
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

fn key_input(key: VIRTUAL_KEY, unit: u16, flags: KEYBD_EVENT_FLAGS) -> INPUT {
    INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: key, wScan: unit, dwFlags: flags, time: 0, dwExtraInfo: 0 } } }
}

fn chord_down_up(keys: &[VIRTUAL_KEY]) -> Result<(), String> {
    let down = keys.iter().map(|key| key_input(*key, 0, KEYBD_EVENT_FLAGS(0)));
    let up = keys.iter().rev().map(|key| key_input(*key, 0, KEYEVENTF_KEYUP));
    let inputs: Vec<INPUT> = down.chain(up).collect();
    if unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) } as usize == inputs.len() { Ok(()) } else { Err("Windows didn't allow pressing keys here.".into()) }
}
