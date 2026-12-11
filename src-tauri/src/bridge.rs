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
    let port = free_port()?;
    let directory = bridge_dir(resource_dir)?;
    std::fs::create_dir_all(data_dir).map_err(|error| format!("data directory: {error}"))?;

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

    let interpreter = python_command(&directory);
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
        .env("PYTHONPATH", python_path.join(":"))
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|error| format!("could not start the bridge with {interpreter}: {error}"))?;

    let deadline = Instant::now() + Duration::from_secs(45);
    loop {
        if health_ok(port) {
            break;
        }
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!("the bridge exited while starting ({status})"));
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            return Err("the bridge did not answer /health within 45 seconds".to_string());
        }
        std::thread::sleep(Duration::from_millis(200));
    }

    let token = read_token(&data_dir.join("bridge.token"), deadline)?;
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

    #[test]
    fn a_missing_token_is_reported_rather_than_waited_on_forever() {
        let directory = std::env::temp_dir().join(format!("aira-bridge-token-{}", std::process::id()));
        std::fs::create_dir_all(&directory).unwrap();
        let result = read_token(&directory.join("bridge.token"), Instant::now() + Duration::from_millis(200));
        assert!(result.is_err());
        std::fs::remove_dir_all(&directory).ok();
    }
}
