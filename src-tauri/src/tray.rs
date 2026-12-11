//! The tray icon: show or hide the window, start a chat, quit.
//!
//! Close-to-tray is the behaviour a desktop app is expected to have, so closing
//! the window hides it and the app keeps running; Quit is the only thing that
//! ends the process (and with it the bridge).

use std::sync::Mutex;

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

pub const TRAY_ID: &str = "aira-tray";

pub const MENU_SHOW: &str = "tray-show";
pub const MENU_NEW_CHAT: &str = "tray-new-chat";
pub const MENU_QUIT: &str = "tray-quit";

/// What the tray says about the app without opening it: a run in flight, or how
/// many finished while the window was hidden. The icon stays the placeholder, so
/// the tooltip is the only surface that can carry this.
#[derive(Default)]
pub struct Status {
    inner: Mutex<(bool, u32)>,
}

impl Status {
    pub fn set(&self, working: bool, finished: u32) {
        if let Ok(mut held) = self.inner.lock() {
            *held = (working, finished);
        }
    }

    pub fn clear_finished(&self) {
        if let Ok(mut held) = self.inner.lock() {
            held.1 = 0;
        }
    }

    fn read(&self) -> (bool, u32) {
        self.inner.lock().map(|held| *held).unwrap_or((false, 0))
    }
}

pub fn describe(working: bool, finished: u32) -> String {
    match (working, finished) {
        (true, _) => "Aira Desktop: working".to_string(),
        (false, 1) => "Aira Desktop: 1 finished reply".to_string(),
        (false, count) if count > 1 => format!("Aira Desktop: {count} finished replies"),
        _ => "Aira Desktop".to_string(),
    }
}

pub fn refresh(app: &AppHandle) {
    let (working, finished) = app.state::<Status>().read();
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let text = describe(working, finished);
        let _ = tray.set_tooltip(Some(text.as_str()));
    }
}

pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, MENU_SHOW, "Show Aira", true, None::<&str>)?;
    let new_chat = MenuItem::with_id(app, MENU_NEW_CHAT, "New chat", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, MENU_QUIT, "Quit Aira", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &new_chat, &separator, &quit])?;

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .tooltip(describe(false, 0))
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            MENU_SHOW => super::toggle_window(app),
            MENU_NEW_CHAT => super::show_new_chat(app),
            MENU_QUIT => super::quit(app),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                super::toggle_window(tray.app_handle());
            }
        });
    // The placeholder icon is the app's own icon; the shell must not invent one.
    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }
    builder.build(app)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::describe;

    #[test]
    fn the_tray_says_what_the_app_is_doing() {
        assert_eq!(describe(false, 0), "Aira Desktop");
        assert_eq!(describe(true, 0), "Aira Desktop: working");
        assert_eq!(describe(false, 1), "Aira Desktop: 1 finished reply");
        assert_eq!(describe(false, 3), "Aira Desktop: 3 finished replies");
        // A run in flight outranks the count behind it.
        assert_eq!(describe(true, 2), "Aira Desktop: working");
    }
}
