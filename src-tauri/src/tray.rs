//! The tray icon: show or hide the window, start a chat, quit.
//!
//! Close-to-tray is the behaviour a desktop app is expected to have, so closing
//! the window hides it and the app keeps running; Quit is the only thing that
//! ends the process (and with it the bridge).

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

pub const MENU_SHOW: &str = "tray-show";
pub const MENU_NEW_CHAT: &str = "tray-new-chat";
pub const MENU_QUIT: &str = "tray-quit";

pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, MENU_SHOW, "Show Aira", true, None::<&str>)?;
    let new_chat = MenuItem::with_id(app, MENU_NEW_CHAT, "New chat", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, MENU_QUIT, "Quit Aira", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &new_chat, &separator, &quit])?;

    let mut builder = TrayIconBuilder::with_id("aira-tray")
        .tooltip("Aira Desktop")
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
