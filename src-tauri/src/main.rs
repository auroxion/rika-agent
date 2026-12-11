//! The Aira desktop shell.
//!
//! Tauri v2 wrapping the existing web build: one frontend, no duplicated UI. The
//! shell owns three things the browser cannot: a real window (custom titlebar,
//! remembered geometry, native resize), a tray, and the bridge as a sidecar that
//! starts before the web does and dies with the app.

mod bridge;
mod tray;
mod window_state;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use tauri::{
    AppHandle, Manager, RunEvent, State, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};
use window_state::Geometry;

struct Shell {
    bridge: Mutex<Option<bridge::BridgeProcess>>,
    geometry: Mutex<Option<Geometry>>,
    /// Set by the tray's Quit and by the OS asking the app to exit; without it a
    /// close request only hides the window.
    quitting: AtomicBool,
}

fn data_dir(app: &AppHandle) -> std::path::PathBuf {
    app.path()
        .app_data_dir()
        .unwrap_or_else(|_| std::path::PathBuf::from("."))
}

#[tauri::command]
fn minimize(window: tauri::Window) {
    let _ = window.minimize();
}

#[tauri::command]
fn toggle_maximize(window: tauri::Window) {
    let _ = window.toggle_maximize();
}

#[tauri::command]
fn is_maximized(window: tauri::Window) -> bool {
    window.is_maximized().unwrap_or(false)
}

/// The titlebar's close button hides the window, exactly like the OS close
/// button: the app stays in the tray.
#[tauri::command]
fn hide_window(window: tauri::Window) {
    let _ = window.hide();
}

#[tauri::command]
fn bridge_endpoint(shell: State<'_, Shell>) -> Option<(String, String)> {
    shell
        .bridge
        .lock()
        .ok()
        .and_then(|guard| guard.as_ref().map(|process| (process.base_url.clone(), process.token.clone())))
}

fn toggle_window(app: &AppHandle) {
    let Some(window) = app.get_webview_window("main") else { return };
    let visible = window.is_visible().unwrap_or(false);
    if visible && window.is_focused().unwrap_or(false) {
        let _ = window.hide();
    } else {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn show_new_chat(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
        // The web owns routing, so the tray asks the page to go to a new chat
        // rather than trying to know the router's shape.
        let _ = window.eval("window.dispatchEvent(new CustomEvent('aira:new-chat'))");
    }
}

fn quit(app: &AppHandle) {
    let shell = app.state::<Shell>();
    shell.quitting.store(true, Ordering::SeqCst);
    if let Ok(mut guard) = shell.bridge.lock() {
        if let Some(process) = guard.as_mut() {
            process.shutdown();
        }
    }
    app.exit(0);
}

fn remember_geometry(app: &AppHandle, window: &tauri::WebviewWindow) {
    let shell = app.state::<Shell>();
    let Ok(position) = window.outer_position() else { return };
    let Ok(size) = window.inner_size() else { return };
    let maximized = window.is_maximized().unwrap_or(false);
    let geometry = Geometry {
        x: position.x,
        y: position.y,
        width: size.width,
        height: size.height,
        maximized,
    };
    if let Ok(mut guard) = shell.geometry.lock() {
        *guard = Some(geometry);
    }
}

fn build_window(app: &AppHandle) -> tauri::Result<()> {
    let shell = app.state::<Shell>();
    let directory = data_dir(app);
    let saved = window_state::load(&directory);
    let mut builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("Aira Desktop")
        .inner_size(saved.map(|g| g.width as f64).unwrap_or(1280.0), saved.map(|g| g.height as f64).unwrap_or(860.0))
        .min_inner_size(window_state::MIN_WIDTH as f64, window_state::MIN_HEIGHT as f64)
        .resizable(true)
        .maximizable(true)
        .minimizable(true)
        .decorations(false)
        .drag_and_drop(true);

    if let Some(geometry) = saved {
        builder = builder.position(geometry.x as f64, geometry.y as f64);
        if geometry.maximized {
            builder = builder.maximized(true);
        }
    }

    // The web is told where the bridge is before any of its own scripts run, so
    // the first render already has a live runtime rather than flashing the demo.
    if let Ok(guard) = shell.bridge.lock() {
        if let Some(process) = guard.as_ref() {
            let script = format!(
                "window.__AIRA_BRIDGE__ = {{ baseUrl: {}, token: {} }};",
                serde_json::to_string(&process.base_url).unwrap_or_else(|_| "\"\"".into()),
                serde_json::to_string(&process.token).unwrap_or_else(|_| "\"\"".into()),
            );
            builder = builder.initialization_script(&script);
        }
    }

    let window = builder.build()?;
    let handle = app.clone();
    window.on_window_event(move |event| match event {
        WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
            if let Some(window) = handle.get_webview_window("main") {
                remember_geometry(&handle, &window);
            }
        }
        WindowEvent::CloseRequested { api, .. } => {
            let shell = handle.state::<Shell>();
            if !shell.quitting.load(Ordering::SeqCst) {
                // Close-to-tray: the window goes away, the app and its bridge stay.
                api.prevent_close();
                if let Some(window) = handle.get_webview_window("main") {
                    remember_geometry(&handle, &window);
                    let _ = window.hide();
                }
            }
        }
        _ => {}
    });
    Ok(())
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            // A second launch is a request to see the running window, never a
            // second bridge.
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .manage(Shell {
            bridge: Mutex::new(None),
            geometry: Mutex::new(None),
            quitting: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![
            minimize,
            toggle_maximize,
            is_maximized,
            hide_window,
            bridge_endpoint
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let directory = data_dir(&handle);
            let resources = handle.path().resource_dir().ok();
            let process = bridge::start(resources.as_deref(), &directory.join("bridge-data"));
            {
                let shell = handle.state::<Shell>();
                let mut guard = shell.bridge.lock().expect("bridge slot");
                *guard = process.ok();
            }
            build_window(&handle)?;
            tray::build(&handle)?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Aira Desktop failed to start");

    app.run(|handle, event| {
        if let RunEvent::ExitRequested { .. } = event {
            let shell = handle.state::<Shell>();
            shell.quitting.store(true, Ordering::SeqCst);
            if let Ok(guard) = shell.geometry.lock() {
                if let Some(geometry) = *guard {
                    let _ = window_state::save(&data_dir(handle), geometry);
                }
            }
            if let Ok(mut guard) = shell.bridge.lock() {
                if let Some(process) = guard.as_mut() {
                    process.shutdown();
                }
            }
        }
    });
}

fn main() {
    run();
}
