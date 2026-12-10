use std::fs::File;
use std::io::Read;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DesktopSession {
    pub token: String,
    pub endpoint: String,
}

pub fn session_token() -> std::io::Result<String> {
    let mut bytes = [0_u8; 24];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

pub fn local_session(port: u16) -> std::io::Result<DesktopSession> {
    Ok(DesktopSession {
        token: session_token()?,
        endpoint: format!("ws://127.0.0.1:{port}/ws"),
    })
}
