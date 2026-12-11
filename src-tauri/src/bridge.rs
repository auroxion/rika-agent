//! The bridge as a managed sidecar.
//!
//! The user should never start a Python process by hand. The shell picks a free
//! loopback port, starts `uvicorn aira_backend:app` against its own data
//! directory, waits for `/health`, and reads the token the bridge writes for
//! itself (0600, next to its data). The web is pointed at that pair before it
//! renders, and the child is killed when the app exits.

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

pub struct BridgeProcess {
    child: Child,
    pub base_url: String,
    pub token: String,
    pub data_dir: PathBuf,
}

impl BridgeProcess {
    /// Whether the bridge process is still running. `try_wait` reaps a child
    /// that exited, so this is also how the crash watcher notices the death.
    pub fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    pub fn shutdown(&mut self) {
        // SIGKILL rather than SIGTERM: a wedged event loop must not outlive the
        // window that owns it.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for BridgeProcess {
    fn drop(&mut self) {
        self.shutdown();
    }
}

/// A port the OS says is free right now. The listener is closed before the
/// bridge binds it, which is the same small race every desktop app takes.
pub fn free_port() -> Result<u16, String> {
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|error| format!("no free port: {error}"))?;
    let port = listener.local_addr().map_err(|error| error.to_string())?.port();
    drop(listener);
    Ok(port)
}

/// The interpreter that runs the bridge.
///
/// The package carries its own relocatable Python next to the bridge
/// (`python-runtime`), because the site-packages beside it are ABI-tagged: a
/// bundle built for 3.12 cannot import on a machine whose python3 is 3.13. The
/// bundled interpreter is used whenever it is there, and the host's `python3` is
/// the fallback for a source checkout or a package whose runtime is missing.
fn python_command(directory: &Path) -> String {
    if let Ok(explicit) = std::env::var("AIRA_BRIDGE_PYTHON") {
        return explicit;
    }
    if let Some(share) = directory.parent() {
        let bundled = share.join("python-runtime").join("bin").join("python3");
        if bundled.is_file() {
            return bundled.display().to_string();
        }
    }
    "python3".to_string()
}

/// Where the bridge module lives: the packaged layout when installed, the source
/// tree in a dev build, and an explicit override for a harness.
fn bridge_dir(resource_dir: Option<&Path>) -> Result<PathBuf, String> {
    if let Ok(explicit) = std::env::var("AIRA_BRIDGE_DIR") {
        let path = PathBuf::from(explicit);
        if path.join("aira_backend.py").is_file() {
            return Ok(path);
        }
    }
    if let Some(resources) = resource_dir {
        let packaged = resources.join("bridge");
        if packaged.join("aira_backend.py").is_file() {
            return Ok(packaged);
        }
    }
    // The layout the release packages build: an executable at <prefix>/bin plus
    // the bridge at <prefix>/share/aira-desktop/bridge, which is what
    // packaging/check_packaged_layout.py assembles and verifies.
    if let Ok(exe) = std::env::current_exe() {
        if let Some(prefix) = exe.parent().and_then(|bin| bin.parent()) {
            let packaged = prefix.join("share").join("aira-desktop").join("bridge");
            if packaged.join("aira_backend.py").is_file() {
                return Ok(packaged);
            }
        }
    }
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../src/bridge");
    if source.join("aira_backend.py").is_file() {
        return Ok(source);
    }
    Err("the bridge module was not found next to the app".to_string())
}

fn read_token(path: &Path, deadline: Instant) -> Result<String, String> {
    loop {
        if let Ok(raw) = std::fs::read_to_string(path) {
            let token = raw.trim().to_string();
            if !token.is_empty() {
                return Ok(token);
            }
        }
        if Instant::now() >= deadline {
            return Err(format!("the bridge did not write a token at {}", path.display()));
        }
        std::thread::sleep(Duration::from_millis(120));
    }
}

/// Where the bridge's own output goes.
///
/// The shell used to send the child's stdout and stderr to /dev/null, so a
/// runtime that died on an import left the window with "cannot connect" and the
/// user with nothing to send us. Every launch now writes a header naming the
/// exact command, and everything the bridge prints lands under it.
fn bridge_log_path(data_dir: &Path) -> PathBuf {
    data_dir.join("bridge.log")
}

/// One file, rotated once it grows past this, so a chatty runtime cannot fill
/// the disk across launches.
const LOG_ROTATE_BYTES: u64 = 1_048_576;
/// Enough of the tail to read in the window; the whole file is on disk.
const LOG_TAIL_LINES: usize = 3;

fn open_bridge_log(data_dir: &Path) -> Result<std::fs::File, String> {
    let path = bridge_log_path(data_dir);
    if std::fs::metadata(&path).map(|meta| meta.len() > LOG_ROTATE_BYTES).unwrap_or(false) {
        let _ = std::fs::rename(&path, data_dir.join("bridge.log.1"));
    }
    std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
        .map_err(|error| format!("bridge log {}: {error}", path.display()))
}

/// Append one line to a bridge log from outside a launch, so the shell's own
/// steps land in the same file as the runtime's output.
pub fn note(data_dir: &Path, line: &str) {
    let path = bridge_log_path(data_dir);
    if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let _ = writeln!(file, "    {line}");
    }
}

/// Which build wrote this log. Packaging sets AIRA_BUILD_VERSION to the version
/// with its pkgrel, because two packages that behave differently must not be
/// indistinguishable from a log file or from `pacman -Q`.
fn build_version() -> &'static str {
    option_env!("AIRA_BUILD_VERSION").unwrap_or(env!("CARGO_PKG_VERSION"))
}

fn launch_stamp() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs())
        .unwrap_or(0)
}

/// The last few things the bridge said, on one line, for the message the window
/// shows. The banner is a paragraph, so newlines would collapse into a wall of
/// text; the file keeps the traceback intact.
/// What the bridge said about a startup it refused, in its own words.
///
/// The bridge writes this file when it cannot build its runtime, because the
/// useful sentence there is followed by a traceback: reading the file beats
/// picking lines out of the log. The shell deletes it before each launch, so a
/// file found afterwards belongs to the launch that just failed.
fn startup_error(data_dir: &Path) -> Option<String> {
    let raw = std::fs::read_to_string(data_dir.join("bridge.startup-error")).ok()?;
    let joined: Vec<&str> = raw.lines().map(str::trim).filter(|line| !line.is_empty()).collect();
    if joined.is_empty() {
        return None;
    }
    Some(joined.join(" | "))
}

fn log_tail(data_dir: &Path, lines: usize) -> Option<String> {
    let raw = std::fs::read_to_string(bridge_log_path(data_dir)).ok()?;
    let collected: Vec<&str> = raw.lines().map(str::trim).filter(|line| !line.is_empty()).collect();
    if collected.is_empty() {
        return None;
    }
    let start = collected.len().saturating_sub(lines);
    let joined = collected[start..].join(" | ");
    let clipped: String = joined.chars().take(600).collect();
    Some(clipped)
}

/// A start failure with the bridge's own last words and the log path behind it,
/// so the window can say why instead of only that it cannot connect.
fn with_log(reason: String, data_dir: &Path) -> String {
    let path = bridge_log_path(data_dir);
    if let Some(reported) = startup_error(data_dir) {
        return format!("{reason}: {reported} (log: {})", path.display());
    }
    match log_tail(data_dir, LOG_TAIL_LINES) {
        Some(tail) => format!("{reason}: {tail} (log: {})", path.display()),
        None => format!("{reason} (log: {} is empty, the bridge printed nothing)", path.display()),
    }
}

/// One raw HTTP request over loopback: enough for a health probe without pulling
/// an HTTP client into the shell.
fn health_ok(port: u16) -> bool {
    let address = format!("127.0.0.1:{port}");
    let Ok(mut stream) = TcpStream::connect_timeout(
        &address.parse().expect("loopback address"),
        Duration::from_millis(400),
    ) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(800)));
    if stream
        .write_all(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .is_err()
    {
        return false;
    }
    let mut response = String::new();
    if stream.read_to_string(&mut response).is_err() {
        return false;
    }
    response.starts_with("HTTP/1.1 200") && response.contains("\"status\":\"ok\"")
}

pub fn start(resource_dir: Option<&Path>, data_dir: &Path) -> Result<BridgeProcess, String> {
    start_with(resource_dir, data_dir, None)
}

/// `interpreter` overrides the one the layout would pick. The tests hand it a
/// program that fails, which is the only way to see the log path do its job.
fn start_with(
    resource_dir: Option<&Path>,
    data_dir: &Path,
    interpreter: Option<&str>,
) -> Result<BridgeProcess, String> {
    let port = free_port()?;
    let directory = bridge_dir(resource_dir)?;
    std::fs::create_dir_all(data_dir)
        .map_err(|error| format!("data directory {}: {error}", data_dir.display()))?;

    // Dependencies the package ships sit next to the bridge, so the app does not
    // depend on whatever the distribution's Python happens to have installed.
    let mut python_path = Vec::new();
    if let Some(share) = directory.parent() {
        let bundled = share.join("python");
        if bundled.is_dir() {
            python_path.push(bundled.display().to_string());
        }
    }
    if let Ok(existing) = std::env::var("PYTHONPATH") {
        python_path.push(existing);
    }

    let interpreter = interpreter
        .map(str::to_string)
        .unwrap_or_else(|| python_command(&directory));
    let python_path = python_path.join(":");

    // The header is the invocation itself: a user who reports a failure can copy
    // it into a terminal and see the same thing, and so can we.
    let mut log = open_bridge_log(data_dir)?;
    let _ = writeln!(
        log,
        "=== {} shell {} starting: {interpreter} -m uvicorn aira_backend:app --host 127.0.0.1 --port {port} --log-level warning\n    cwd {}\n    AIRA_DATA_DIR {}\n    PYTHONPATH {}",
        launch_stamp(),
        build_version(),
        directory.display(),
        data_dir.display(),
        python_path
    );
    let log_stdout = log.try_clone().map_err(|error| format!("bridge log: {error}"))?;
    // The child's own stdout and stderr go to the log, but the shell's verdict on
    // the launch has to go there too: with the runtime at --log-level warning a
    // healthy start and a silent death both left the log holding only the header,
    // which is exactly the ambiguity that made a real install impossible to read.
    let mut outcome = log.try_clone().map_err(|error| format!("bridge log: {error}"))?;
    let _ = writeln!(outcome, "    waiting for /health on 127.0.0.1:{port} (45s)");
    // Anything the bridge reports from here belongs to this launch.
    let _ = std::fs::remove_file(data_dir.join("bridge.startup-error"));

    let mut child = Command::new(&interpreter)
        .current_dir(&directory)
        .arg("-m")
        .arg("uvicorn")
        .arg("aira_backend:app")
        .arg("--host")
        .arg("127.0.0.1")
        .arg("--port")
        .arg(port.to_string())
        .arg("--log-level")
        .arg("warning")
        .env("AIRA_DATA_DIR", data_dir)
        .env("PYTHONPATH", &python_path)
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::from(log_stdout))
        .stderr(Stdio::from(log))
        .spawn()
        .map_err(|error| {
            let _ = writeln!(outcome, "    spawn failed: {error}");
            with_log(format!("could not start the bridge with {interpreter}: {error}"), data_dir)
        })?;
    let _ = writeln!(outcome, "    spawned, pid {}", child.id());

    let started_at = Instant::now();
    let deadline = started_at + Duration::from_secs(45);
    loop {
        if health_ok(port) {
            let _ = writeln!(
                outcome,
                "    ready: /health answered after {} ms",
                started_at.elapsed().as_millis()
            );
            break;
        }
        if let Ok(Some(status)) = child.try_wait() {
            let _ = writeln!(outcome, "    the child exited while starting: {status}");
            return Err(with_log(format!("the bridge exited while starting ({status})"), data_dir));
        }
        if Instant::now() >= deadline {
            let _ = writeln!(
                outcome,
                "    timeout: no /health after 45 s, killing pid {}",
                child.id()
            );
            let _ = child.kill();
            let _ = child.wait();
            return Err(with_log(
                "the bridge did not answer /health within 45 seconds".to_string(),
                data_dir,
            ));
        }
        std::thread::sleep(Duration::from_millis(200));
    }

    let token = match read_token(&data_dir.join("bridge.token"), deadline) {
        Ok(token) => {
            let _ = writeln!(outcome, "    handover: token read, the window gets 127.0.0.1:{port}");
            token
        }
        Err(error) => {
            let _ = writeln!(outcome, "    handover failed: {error}");
            return Err(with_log(error, data_dir));
        }
    };
    Ok(BridgeProcess {
        child,
        base_url: format!("http://127.0.0.1:{port}"),
        token,
        data_dir: data_dir.to_path_buf(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_free_port_is_offered_and_released() {
        // free_port binds port 0 and drops the listener, so the number it hands
        // back is bindable again. On a busy machine another process can take the
        // released port in the microseconds between, so a fresh port is asked for
        // instead of failing the suite on that race.
        for attempt in 1..=5 {
            let port = free_port().expect("a port");
            assert!(port > 0);
            if let Ok(listener) = TcpListener::bind(("127.0.0.1", port)) {
                assert_eq!(listener.local_addr().expect("an address").port(), port);
                return;
            }
            assert!(attempt < 5, "free_port kept handing back ports another process had taken");
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_child_that_exited_is_not_alive() {
        let child = Command::new("sh")
            .arg("-c")
            .arg("exit 0")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .expect("a shell");
        let mut process = BridgeProcess {
            child,
            base_url: String::new(),
            token: String::new(),
            data_dir: PathBuf::new(),
        };
        std::thread::sleep(Duration::from_millis(300));
        assert!(!process.is_alive());
    }

    #[cfg(unix)]
    #[test]
    fn a_failed_start_carries_the_bridge_own_output() {
        use std::os::unix::fs::PermissionsExt;

        let root = std::env::temp_dir().join(format!("aira-bridge-fail-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        // What a bridge that dies on an import looks like from the shell's side:
        // a process that writes to stderr and exits before it ever listens.
        let script = root.join("failing-python");
        std::fs::write(
            &script,
            "#!/bin/sh\necho 'Traceback (most recent call last):' >&2\necho 'ModuleNotFoundError: No module named uvicorn' >&2\nexit 1\n",
        )
        .unwrap();
        let mut permissions = std::fs::metadata(&script).unwrap().permissions();
        permissions.set_mode(0o755);
        std::fs::set_permissions(&script, permissions).unwrap();

        let data_dir = root.join("bridge-data");
        let error = match start_with(None, &data_dir, Some(script.to_str().unwrap())) {
            Ok(_) => panic!("a failing interpreter must not produce a bridge"),
            Err(error) => error,
        };
        assert!(
            error.contains("ModuleNotFoundError: No module named uvicorn"),
            "the error the window shows carries the bridge's own output: {error}"
        );
        assert!(error.contains("bridge.log"), "the error names the log: {error}");
        let logged = std::fs::read_to_string(data_dir.join("bridge.log")).unwrap();
        assert!(logged.contains("starting:"), "the log opens with the invocation: {logged}");
        assert!(
            logged.contains("the child exited while starting"),
            "the log records how the launch ended, not only that it began: {logged}"
        );
        assert!(logged.contains("failing-python"), "the header names the interpreter: {logged}");
        std::fs::remove_dir_all(&root).ok();
    }

    #[test]
    fn a_missing_token_is_reported_rather_than_waited_on_forever() {
        let directory = std::env::temp_dir().join(format!("aira-bridge-token-{}", std::process::id()));
        std::fs::create_dir_all(&directory).unwrap();
        let result = read_token(&directory.join("bridge.token"), Instant::now() + Duration::from_millis(200));
        assert!(result.is_err());
        std::fs::remove_dir_all(&directory).ok();
    }
}
