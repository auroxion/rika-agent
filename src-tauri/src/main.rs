//! The Aira desktop shell.
//!
//! Tauri v2 wrapping the existing web build: one frontend, no duplicated UI. The
//! shell owns three things the browser cannot: a real window (custom titlebar,
//! remembered geometry, native resize), a tray, and the bridge as a sidecar that
//! starts before the web does and dies with the app.

mod bridge;
mod tray;
mod window_state;

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use tauri::{
    AppHandle, Emitter, Manager, RunEvent, State, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};
use window_state::Geometry;

struct Shell {
    bridge: Mutex<Option<bridge::BridgeProcess>>,
    geometry: Mutex<Option<Geometry>>,
    /// Set by the tray's Quit and by the OS asking the app to exit; without it a
    /// close request only hides the window.
    quitting: AtomicBool,
    /// Bumped every time a bridge is started, so the crash watcher can report a
    /// death once per process rather than on every tick.
    generation: AtomicU64,
    /// Why the runtime is not there, when the shell knows: the window says this
    /// rather than only that something is wrong.
    bridge_error: Mutex<Option<String>>,
    /// Identifies this run of the app, so the page can tell an endpoint it saved
    /// during this session (a restarted runtime) from one left by the last run.
    launch: String,
}

/// The endpoint is put into the page before any of its scripts run, so the app
/// never renders against a runtime it cannot reach. A runtime restarted during
/// the session gets a new port and token, and the page saves the new pair under
/// the same launch id, which is how a reload picks it up rather than the pair
/// this window was created with.
fn endpoint_script(base_url: &str, token: &str, launch: &str) -> String {
    format!(
        r#"(function () {{
  var injected = {{ baseUrl: {base_url}, token: {token}, launch: {launch} }};
  var stored = null;
  try {{ stored = JSON.parse(localStorage.getItem('aira.bridge.endpoint') || 'null') }} catch (error) {{}}
  if (stored && stored.baseUrl && stored.launch === injected.launch) {{ injected = stored }}
  window.__AIRA_BRIDGE__ = injected;
  try {{ localStorage.setItem('aira.bridge.endpoint', JSON.stringify(injected)) }} catch (error) {{}}
}})();"#,
        base_url = serde_json::to_string(base_url).unwrap_or_else(|_| "\"\"".into()),
        token = serde_json::to_string(token).unwrap_or_else(|_| "\"\"".into()),
        launch = serde_json::to_string(launch).unwrap_or_else(|_| "\"\"".into()),
    )
}

/// Where the bridge keeps its log: the shell starts the runtime with this as its
/// data directory, so the shell's own notes have to land in the same folder. They
/// were written one level up, which is why two of them were invisible in the log we
/// asked a user for.
fn bridge_log_dir(app: &AppHandle) -> std::path::PathBuf {
    data_dir(app).join("bridge-data")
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
    // `Window` has maximize/unmaximize rather than a toggle of its own.
    if window.is_maximized().unwrap_or(false) {
        let _ = window.unmaximize();
    } else {
        let _ = window.maximize();
    }
}

#[tauri::command]
fn is_maximized(window: tauri::Window) -> bool {
    window.is_maximized().unwrap_or(false)
}

/// What the window can take from a drop. The composer reads text and code, so
/// that is what a drop offers; anything else is refused out loud rather than
/// accepted and ignored.
const DROP_TEXT_LIMIT: u64 = 1_000_000;
/// The bridge's own ceiling for bytes a client hands it.
const DROP_BINARY_LIMIT: u64 = 2 * 1024 * 1024;

#[derive(Clone, serde::Serialize)]
struct DroppedFile {
    name: String,
    size: u64,
    mime: String,
    /// Text and code arrive as text; an image or a PDF arrives as base64 bytes.
    #[serde(skip_serializing_if = "Option::is_none")]
    text: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    base64: Option<String>,
}

/// Standard base64, written out rather than pulled in as a dependency for the
/// one place the shell needs it.
fn base64_encode(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b = [chunk[0], *chunk.get(1).unwrap_or(&0), *chunk.get(2).unwrap_or(&0)];
        let n = ((b[0] as u32) << 16) | ((b[1] as u32) << 8) | b[2] as u32;
        out.push(ALPHABET[(n >> 18) as usize & 63] as char);
        out.push(ALPHABET[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 { ALPHABET[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if chunk.len() > 2 { ALPHABET[n as usize & 63] as char } else { '=' });
    }
    out
}

/// The binary files a drop accepts: a screenshot is the common case, and a PDF
/// is the other one people reach for.
fn binary_mime(name: &str) -> Option<&'static str> {
    let extension = std::path::Path::new(name)
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    match extension.as_str() {
        "png" => Some("image/png"),
        "jpg" | "jpeg" => Some("image/jpeg"),
        "gif" => Some("image/gif"),
        "webp" => Some("image/webp"),
        "pdf" => Some("application/pdf"),
        _ => None,
    }
}

#[derive(Clone, serde::Serialize)]
struct RefusedFile {
    name: String,
    reason: String,
}

fn text_extension(name: &str) -> bool {
    let extension = std::path::Path::new(name)
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    matches!(
        extension.as_str(),
        "txt" | "md" | "markdown" | "csv" | "tsv" | "json" | "yaml" | "yml" | "toml" | "log"
            | "html" | "css" | "js" | "jsx" | "ts" | "tsx" | "py" | "rs" | "go" | "java" | "c"
            | "h" | "cpp" | "sh" | "sql" | "xml" | "ini" | "cfg"
    )
}

fn mime_for(name: &str) -> String {
    let extension = std::path::Path::new(name)
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    match extension.as_str() {
        "md" | "markdown" => "text/markdown",
        "csv" => "text/csv",
        "json" => "application/json",
        "yaml" | "yml" => "application/yaml",
        "html" => "text/html",
        "css" => "text/css",
        "js" | "jsx" => "text/javascript",
        "ts" | "tsx" => "text/typescript",
        "xml" => "application/xml",
        _ => "text/plain",
    }
    .to_string()
}

/// Split a drop into what the composer can take and what it cannot, with the
/// reason for each refusal.
fn read_dropped(paths: &[std::path::PathBuf]) -> (Vec<DroppedFile>, Vec<RefusedFile>) {
    let mut accepted = Vec::new();
    let mut refused = Vec::new();
    for path in paths {
        let name = path
            .file_name()
            .map(|value| value.to_string_lossy().to_string())
            .unwrap_or_else(|| path.display().to_string());
        if path.is_dir() {
            refused.push(RefusedFile { name, reason: "A folder cannot be attached, only a file.".into() });
            continue;
        }
        let Ok(metadata) = path.metadata() else {
            refused.push(RefusedFile { name, reason: "That file cannot be read.".into() });
            continue;
        };
        if let Some(mime) = binary_mime(&name) {
            if metadata.len() > DROP_BINARY_LIMIT {
                refused.push(RefusedFile {
                    name,
                    reason: "It is larger than 2 MB, which is more than the bridge will store.".into(),
                });
                continue;
            }
            match std::fs::read(path) {
                Ok(bytes) => accepted.push(DroppedFile {
                    name,
                    size: metadata.len(),
                    mime: mime.to_string(),
                    text: None,
                    base64: Some(base64_encode(&bytes)),
                }),
                Err(_) => refused.push(RefusedFile { name, reason: "That file cannot be read.".into() }),
            }
            continue;
        }
        if !text_extension(&name) {
            refused.push(RefusedFile {
                name,
                reason: "Only text, image and PDF files can be attached by dropping them.".into(),
            });
            continue;
        }
        if metadata.len() > DROP_TEXT_LIMIT {
            refused.push(RefusedFile {
                name,
                reason: "It is larger than 1 MB, which is more than a dropped file can carry.".into(),
            });
            continue;
        }
        match std::fs::read_to_string(path) {
            Ok(text) => accepted.push(DroppedFile {
                mime: mime_for(&name),
                size: metadata.len(),
                name,
                text: Some(text),
                base64: None,
            }),
            Err(_) => refused.push(RefusedFile {
                name,
                reason: "That file is not text Aira can read.".into(),
            }),
        }
    }
    (accepted, refused)
}

/// Hand a link to the desktop instead of letting it replace the app.
fn open_externally(url: &str) {
    #[cfg(target_os = "linux")]
    let _ = std::process::Command::new("xdg-open").arg(url).spawn();
    #[cfg(target_os = "macos")]
    let _ = std::process::Command::new("open").arg(url).spawn();
    #[cfg(target_os = "windows")]
    let _ = std::process::Command::new("cmd").args(["/C", "start", "", url]).spawn();
}

/// Whether a navigation stays inside the app. The window shows one app: its own
/// build, served by the shell's custom protocol, or the dev server in a dev run.
fn is_internal(scheme: &str, host: Option<&str>) -> bool {
    match scheme {
        "tauri" | "about" | "data" | "blob" => true,
        "http" | "https" => matches!(host, Some("tauri.localhost") | Some("127.0.0.1") | Some("localhost")),
        _ => false,
    }
}

/// The titlebar's close button hides the window, exactly like the OS close
/// button: the app stays in the tray.
/// The window's title follows the chat, so a task switcher shows what is open.
#[tauri::command]
fn set_window_title(window: tauri::Window, title: String) {
    let trimmed = title.trim();
    let _ = window.set_title(if trimmed.is_empty() { "Aira" } else { trimmed });
}

/// What the page knows and the shell cannot: a run started, or a run finished
/// while the window was hidden. The tray turns that into its tooltip.
#[tauri::command]
fn set_tray_status(app: tauri::AppHandle, working: bool, finished: u32) {
    app.state::<tray::Status>().set(working, finished);
    tray::refresh(&app);
}

#[tauri::command]
fn hide_window(window: tauri::Window) {
    let _ = window.hide();
}

/// Quit from the window's own shortcut. Same path as the tray's Quit: the flag
/// is set first so the close handler does not turn the exit into a hide.
#[tauri::command]
fn quit_app(app: AppHandle) {
    quit(&app);
}

/// Whether the runtime behind the window is up. The web asks this on load and
/// when it is told the bridge went down.
#[tauri::command]
fn bridge_status(app: AppHandle) -> serde_json::Value {
    let running = app
        .state::<Shell>()
        .bridge
        .lock()
        .ok()
        .and_then(|mut guard| guard.as_mut().map(|process| process.is_alive()))
        .unwrap_or(false);
    let error = app.state::<Shell>().bridge_error.lock().ok().and_then(|slot| slot.clone());
    // The page asks for this on mount. Seeing it in the log proves the page is
    // talking to the shell at all, which is the difference between "the window
    // never got the endpoint" and "the window has no shell IPC".
    bridge::note(
        &bridge_log_dir(&app),
        &format!(
            "page asked for bridge status: running={running} error={}",
            error.as_deref().unwrap_or("none")
        ),
    );
    serde_json::json!({ "running": running, "error": error })
}

fn start_bridge(app: &AppHandle) -> Result<(String, String), String> {
    let directory = data_dir(app);
    let resources = app.path().resource_dir().ok();
    let process = bridge::start(resources.as_deref(), &directory.join("bridge-data"))?;
    let pair = (process.base_url.clone(), process.token.clone());
    let shell = app.state::<Shell>();
    {
        let mut guard = shell.bridge.lock().map_err(|_| "the bridge slot is poisoned".to_string())?;
        // Replacing the old process drops it, which kills it.
        *guard = Some(process);
    }
    if let Ok(mut slot) = app.state::<Shell>().bridge_error.lock() {
        *slot = None;
    }
    shell.generation.fetch_add(1, Ordering::SeqCst);
    Ok(pair)
}

/// Start the runtime again after a crash and hand the web the new endpoint. The
/// port and token can both change, so the page has to be reloaded with the pair
/// the shell returns rather than guessing.
#[tauri::command]
async fn restart_bridge(app: AppHandle) -> Result<(String, String), String> {
    tauri::async_runtime::spawn_blocking(move || start_bridge(&app))
        .await
        .map_err(|error| error.to_string())?
}

/// Watch the bridge for the whole life of the app. A dead runtime is a window
/// with nothing behind it, so the web is told once per process and offered a
/// restart instead of quietly failing every request.
fn watch_bridge(app: AppHandle) {
    std::thread::spawn(move || {
        let mut reported: Option<u64> = None;
        loop {
            std::thread::sleep(std::time::Duration::from_secs(2));
            if app.state::<Shell>().quitting.load(Ordering::SeqCst) {
                return;
            }
            let generation = app.state::<Shell>().generation.load(Ordering::SeqCst);
            let alive = app
                .state::<Shell>()
                .bridge
                .lock()
                .ok()
                .and_then(|mut guard| guard.as_mut().map(|process| process.is_alive()))
                .unwrap_or(false);
            if !alive && reported != Some(generation) {
                reported = Some(generation);
                let _ = app.emit("aira:bridge-down", serde_json::json!({ "generation": generation }));
            }
        }
    });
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
    app.state::<Shell>().quitting.store(true, Ordering::SeqCst);
    shutdown_bridge(app);
    app.exit(0);
}

/// Kill the runtime. The guard borrows from the state, so it is created and
/// dropped inside this one expression rather than held across statements.
fn shutdown_bridge(app: &AppHandle) {
    if let Ok(mut guard) = app.state::<Shell>().bridge.lock() {
        if let Some(process) = guard.as_mut() {
            process.shutdown();
        }
    }
}

fn remember_geometry(app: &AppHandle, window: &tauri::WebviewWindow) {
    let Ok(position) = window.outer_position() else { return };
    let Ok(size) = window.inner_size() else { return };
    let maximized = window.is_maximized().unwrap_or(false);
    // A maximized window reports the screen's size, not the size the user chose,
    // so saving that would leave un-maximizing, and the next launch, with a
    // full-screen window and no way back to the size it had. The position is
    // still worth taking: it says which monitor the window is maximized on.
    let previous = app.state::<Shell>().geometry.lock().ok().and_then(|guard| *guard);
    let (width, height) = match (maximized, previous) {
        (true, Some(previous)) => (previous.width, previous.height),
        _ => (size.width, size.height),
    };
    let geometry = Geometry {
        x: position.x,
        y: position.y,
        width,
        height,
        maximized,
    };
    if let Ok(mut guard) = app.state::<Shell>().geometry.lock() {
        *guard = Some(geometry);
    }
}

/// Let the window's own page call the runtime.
///
/// The packaged window loads the app over Tauri's custom scheme, so on Linux its
/// origin is `tauri://localhost`. WebKit refuses cross-origin requests from a
/// page on a custom scheme unless that scheme is registered as CORS-enabled, and
/// wry registers `tauri` as secure but not CORS-enabled. The result is the
/// failure that looks like a dead runtime: the page renders, its first request to
/// the bridge never leaves the webview, and the bridge log shows nothing at all -
/// not even a preflight.
///
/// This is the registration wry does not make. It changes no permission the page
/// has: the bridge still checks its token on every call.
#[cfg(target_os = "linux")]
fn allow_app_scheme_cross_origin(app: &AppHandle) {
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    let result = window.with_webview(|webview| {
        use webkit2gtk::{SecurityManagerExt, WebContextExt, WebViewExt};
        let Some(context) = webview.inner().context() else {
            return;
        };
        let Some(manager) = context.security_manager() else {
            return;
        };
        manager.register_uri_scheme_as_cors_enabled("tauri");
    });
    if let Err(error) = result {
        // Worth saying out loud: without it the window cannot reach its runtime.
        eprintln!("[aira] could not allow the app scheme to make cross-origin requests: {error}");
    }
}

#[cfg(not(target_os = "linux"))]
fn allow_app_scheme_cross_origin(_app: &AppHandle) {}

fn build_window(app: &AppHandle) -> tauri::Result<()> {
    let directory = data_dir(app);
    let saved = window_state::load(&directory);
    // Seed the remembered geometry before the window exists: an app that starts
    // maximized gets its first resize event while maximized, and without this the
    // size the user had would be replaced by the screen's on that first event.
    if let Ok(mut guard) = app.state::<Shell>().geometry.lock() {
        *guard = saved;
    }
    let mut builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("Aira Desktop")
        .inner_size(saved.map(|g| g.width as f64).unwrap_or(1280.0), saved.map(|g| g.height as f64).unwrap_or(860.0))
        .min_inner_size(window_state::MIN_WIDTH as f64, window_state::MIN_HEIGHT as f64)
        .resizable(true)
        .maximizable(true)
        .minimizable(true)
        .decorations(false)
        .on_navigation(|url| {
            if is_internal(url.scheme(), url.host_str()) {
                return true;
            }
            // A link in a chat belongs in the browser the user already has, not
            // in the window that is meant to be the app.
            open_externally(url.as_str());
            false
        });

    if let Some(geometry) = saved {
        builder = builder.position(geometry.x as f64, geometry.y as f64);
        if geometry.maximized {
            builder = builder.maximized(true);
        }
    }

    // The web is told where the bridge is before any of its own scripts run, so
    // the first render already has a live runtime rather than flashing the demo.
    // The guard borrows from the state, so the state is bound first and both
    // live inside this block; the script it produces is owned.
    let endpoint = {
        let shell = app.state::<Shell>();
        let guard = shell.bridge.lock();
        guard.ok().and_then(|guard| {
            guard.as_ref().map(|process| {
                (
                    endpoint_script(&process.base_url, &process.token, &shell.launch),
                    process.base_url.clone(),
                )
            })
        })
    };
    // Whether the page was handed an endpoint at all is the difference between
    // "the window never learned where the runtime is" and "it knew and could not
    // reach it", and only the shell knows it. The address goes in the line too, so
    // the next question (did the page dial the right port?) is answered as well.
    let injected = endpoint.as_ref().map(|(_, url)| url.clone());
    if let Some((script, _)) = endpoint {
        builder = builder.initialization_script(&script);
    }

    let window = builder.build()?;
    bridge::note(
        &bridge_log_dir(app),
        &match &injected {
            Some(url) => format!("window built: endpoint injected=true ({url})"),
            None => "window built: endpoint injected=false".to_string(),
        },
    );

    // A window remembered on a display that is no longer attached would open
    // off-screen, which looks like the app failing to start.
    if let Some(geometry) = saved {
        if let Ok(monitors) = window.available_monitors() {
            let rects: Vec<(i32, i32, u32, u32)> = monitors
                .iter()
                .map(|monitor| {
                    let position = monitor.position();
                    let size = monitor.size();
                    (position.x, position.y, size.width, size.height)
                })
                .collect();
            let placed = window_state::clamp_to_monitors(geometry, &rects);
            if placed.x != geometry.x || placed.y != geometry.y {
                let _ = window.set_position(tauri::PhysicalPosition::new(placed.x, placed.y));
            }
        }
    }

    let handle = app.clone();
    window.on_window_event(move |event| match event {
        WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
            if let Some(window) = handle.get_webview_window("main") {
                remember_geometry(&handle, &window);
            }
        }
        WindowEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. }) => {
            // A drop is answered: the files the composer can take are handed to
            // it, and everything else comes back with a reason to show.
            let (accepted, refused) = read_dropped(&paths);
            if let Some(window) = handle.get_webview_window("main") {
                let _ = window.set_focus();
            }
            if !accepted.is_empty() {
                let _ = handle.emit("aira:files-dropped", accepted);
            }
            if !refused.is_empty() {
                let _ = handle.emit("aira:files-refused", refused);
            }
        }
        WindowEvent::Focused(true) => {
            // The user is looking at the window again, so the tray stops
            // counting replies they have already seen.
            handle.state::<tray::Status>().clear_finished();
            tray::refresh(&handle);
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
        .plugin(tauri_plugin_notification::init())
        .manage(tray::Status::default())
        .manage(Shell {
            bridge: Mutex::new(None),
            geometry: Mutex::new(None),
            quitting: AtomicBool::new(false),
            generation: AtomicU64::new(0),
            bridge_error: Mutex::new(None),
            launch: format!(
                "{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|elapsed| elapsed.as_millis())
                    .unwrap_or(0)
            ),
        })
        .invoke_handler(tauri::generate_handler![
            minimize,
            toggle_maximize,
            is_maximized,
            hide_window,
            bridge_endpoint,
            bridge_status,
            restart_bridge,
            quit_app,
            set_window_title,
            set_tray_status
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let directory = data_dir(&handle);
            let resources = handle.path().resource_dir().ok();
            let process = bridge::start(resources.as_deref(), &directory.join("bridge-data"));
            {
                match process {
                    Ok(started) => {
                        *handle.state::<Shell>().bridge.lock().expect("bridge slot") = Some(started);
                        handle.state::<Shell>().generation.fetch_add(1, Ordering::SeqCst);
                    }
                    Err(error) => {
                        // Not fatal: the window still opens and offers a restart,
                        // which is better than a blank window that never appears.
                        eprintln!("[aira] the bridge did not start: {error}");
                        if let Ok(mut slot) = handle.state::<Shell>().bridge_error.lock() {
                            *slot = Some(error);
                        }
                    }
                }
            }
            build_window(&handle)?;
            allow_app_scheme_cross_origin(&handle);
            tray::build(&handle)?;
            watch_bridge(handle.clone());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Aira Desktop failed to start");

    app.run(|handle, event| {
        if let RunEvent::ExitRequested { .. } = event {
            handle.state::<Shell>().quitting.store(true, Ordering::SeqCst);
            let geometry = handle.state::<Shell>().geometry.lock().ok().and_then(|guard| *guard);
            if let Some(geometry) = geometry {
                let _ = window_state::save(&data_dir(handle), geometry);
            }
            shutdown_bridge(handle);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::{base64_encode, binary_mime, is_internal, read_dropped, text_extension};

    #[test]
    fn the_apps_own_pages_are_internal() {
        assert!(is_internal("tauri", Some("localhost")));
        assert!(is_internal("http", Some("127.0.0.1")));
        assert!(is_internal("blob", None));
    }

    #[test]
    fn only_text_and_code_files_can_be_dropped() {
        assert!(text_extension("notes.md"));
        assert!(text_extension("main.rs"));
        assert!(!text_extension("photo.png"));
        assert!(!text_extension("archive.zip"));
    }

    #[test]
    fn a_dropped_text_file_arrives_with_its_name_and_body() {
        let directory = std::env::temp_dir().join(format!("aira-drop-{}", std::process::id()));
        std::fs::create_dir_all(&directory).unwrap();
        let path = directory.join("todo.txt");
        std::fs::write(&path, "buy milk").unwrap();
        let (accepted, refused) = read_dropped(std::slice::from_ref(&path));
        assert!(refused.is_empty());
        assert_eq!(accepted.len(), 1);
        assert_eq!(accepted[0].name, "todo.txt");
        assert_eq!(accepted[0].text.as_deref(), Some("buy milk"));
        std::fs::remove_dir_all(&directory).ok();
    }

    #[test]
    fn a_dropped_binary_is_refused_with_a_reason() {
        let directory = std::env::temp_dir().join(format!("aira-drop-bin-{}", std::process::id()));
        std::fs::create_dir_all(&directory).unwrap();
        // A zip is the case with no path through the composer: images and PDFs
        // are accepted as bytes, everything else is refused out loud.
        let path = directory.join("archive.zip");
        std::fs::write(&path, [0u8, 1, 2, 3]).unwrap();
        let (accepted, refused) = read_dropped(std::slice::from_ref(&path));
        assert!(accepted.is_empty());
        assert_eq!(refused.len(), 1);
        assert!(refused[0].reason.contains("Only text, image and PDF files"));
        std::fs::remove_dir_all(&directory).ok();
    }

    #[test]
    fn a_screenshot_and_a_pdf_are_recognised_by_their_names() {
        assert_eq!(binary_mime("shot.PNG"), Some("image/png"));
        assert_eq!(binary_mime("photo.jpeg"), Some("image/jpeg"));
        assert_eq!(binary_mime("report.pdf"), Some("application/pdf"));
        assert_eq!(binary_mime("notes.md"), None);
        assert_eq!(binary_mime("archive.zip"), None);
    }

    #[test]
    fn base64_matches_the_standard_encoding() {
        assert_eq!(base64_encode(b""), "");
        assert_eq!(base64_encode(b"f"), "Zg==");
        assert_eq!(base64_encode(b"fo"), "Zm8=");
        assert_eq!(base64_encode(b"foo"), "Zm9v");
        assert_eq!(base64_encode(b"foobar"), "Zm9vYmFy");
    }

    #[test]
    fn a_dropped_screenshot_arrives_as_base64() {
        let directory = std::env::temp_dir().join(format!("aira-drop-png-{}", std::process::id()));
        std::fs::create_dir_all(&directory).unwrap();
        let path = directory.join("shot.png");
        // The smallest real PNG header is enough: the shell passes bytes through.
        std::fs::write(&path, [0x89u8, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a]).unwrap();
        let (accepted, refused) = read_dropped(std::slice::from_ref(&path));
        assert!(refused.is_empty());
        assert_eq!(accepted.len(), 1);
        assert_eq!(accepted[0].mime, "image/png");
        assert!(accepted[0].text.is_none());
        assert_eq!(accepted[0].base64.as_deref(), Some("iVBORw0KGgo="));
        std::fs::remove_dir_all(&directory).ok();
    }

    #[test]
    fn a_link_somewhere_else_is_not() {
        assert!(!is_internal("https", Some("example.com")));
        assert!(!is_internal("mailto", None));
        assert!(!is_internal("file", None));
    }
}

fn main() {
    run();
}
