//! The bar of voice control: a small window above everything else that never takes the keyboard, so the program the
//! person works in stays in front.

use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

pub const LABEL: &str = "voice";
/// The service knows the bar by this title and never reads it as the person's program.
const TITLE: &str = "Vatra voice control";
const WIDTH: f64 = 460.0;
const HEIGHT: f64 = 76.0;

fn microphone() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyG)
}

fn escape() -> Shortcut {
    Shortcut::new(None, Code::Escape)
}

fn shortcut(app: &AppHandle, keys: Shortcut, event: &'static str) {
    // Another program may own the keys. The buttons on the bar still work then.
    let _ = app.global_shortcut().on_shortcut(keys, move |app, _, pressed| {
        if pressed.state() == ShortcutState::Pressed {
            let _ = app.emit_to(LABEL, event, ());
        }
    });
}

/// Shows or removes the bar.
#[tauri::command]
pub async fn voice_bar(app: AppHandle, open: bool) -> Result<(), String> {
    let window = app.get_webview_window(LABEL);
    if !open {
        let _ = app.global_shortcut().unregister(microphone());
        let _ = app.global_shortcut().unregister(escape());
        return window.map_or(Ok(()), |window| window.destroy().map_err(|error| error.to_string()));
    }
    if window.is_some() {
        return Ok(());
    }
    let window = WebviewWindowBuilder::new(&app, LABEL, WebviewUrl::App("index.html?voice".into()))
        .title(TITLE)
        .inner_size(WIDTH, HEIGHT)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .focusable(false)
        .focused(false)
        .build()
        .map_err(|error| error.to_string())?;
    if let Ok(Some(monitor)) = window.primary_monitor() {
        let scale = monitor.scale_factor();
        let left = f64::from(monitor.position().x) / scale + (f64::from(monitor.size().width) / scale - WIDTH) / 2.0;
        let _ = window.set_position(tauri::LogicalPosition::new(left, f64::from(monitor.position().y) / scale + 14.0));
    }
    shortcut(&app, microphone(), "vatra://voice-microphone");
    Ok(())
}

/// As tall as what it shows, so it never covers more of the screen than that.
#[tauri::command]
pub fn voice_bar_height(app: AppHandle, height: f64) -> Result<(), String> {
    let Some(window) = app.get_webview_window(LABEL) else { return Ok(()) };
    window.set_size(tauri::LogicalSize::new(WIDTH, height.clamp(48.0, 260.0))).map_err(|error| error.to_string())
}

/// Esc stops voice control, but belongs to it only while it does something.
#[tauri::command]
pub fn voice_bar_escape(app: AppHandle, on: bool) {
    if on {
        shortcut(&app, escape(), "vatra://voice-halt");
    } else {
        let _ = app.global_shortcut().unregister(escape());
    }
}
