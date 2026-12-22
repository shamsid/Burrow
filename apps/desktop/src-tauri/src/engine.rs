//! Starting, watching and stopping the engine sidecar.

use std::sync::Mutex;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;
use tokio::sync::watch;

/// How long the screens wait for the engine before showing an error.
const READY_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Clone, Debug, Serialize)]
pub struct EngineInfo {
    pub port: u16,
    pub token: String,
}

#[derive(Deserialize)]
struct ReadyLine {
    event: String,
    port: u16,
}

#[derive(Clone, Debug)]
enum Status {
    Starting,
    Ready(EngineInfo),
    Failed(String),
}

pub struct EngineState {
    status: watch::Sender<Status>,
    child: Mutex<Option<CommandChild>>,
}

impl Default for EngineState {
    fn default() -> Self {
        Self {
            status: watch::channel(Status::Starting).0,
            child: Mutex::new(None),
        }
    }
}

impl EngineState {
    pub async fn wait_ready(&self) -> Result<EngineInfo, String> {
        let mut rx = self.status.subscribe();
        let wait = async {
            loop {
                match &*rx.borrow_and_update() {
                    Status::Ready(info) => return Ok(info.clone()),
                    Status::Failed(why) => return Err(why.clone()),
                    Status::Starting => {}
                }
                if rx.changed().await.is_err() {
                    return Err("The engine stopped".to_string());
                }
            }
        };
        tokio::time::timeout(READY_TIMEOUT, wait)
            .await
            .unwrap_or_else(|_| Err("The engine took too long to start".to_string()))
    }

    pub fn stop(&self) {
        if let Some(child) = self.child.lock().expect("engine lock").take() {
            let _ = child.kill();
        }
    }

    fn set(&self, status: Status) {
        self.status.send_replace(status);
    }
}

/// A 256-bit random token, hex encoded. It never leaves this process and the engine.
fn new_token() -> Result<String, getrandom::Error> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes)?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

/// Parse one stdout line from the engine; only the ready line matters.
fn parse_ready(line: &str) -> Option<u16> {
    let parsed: ReadyLine = serde_json::from_str(line.trim()).ok()?;
    (parsed.event == "ready").then_some(parsed.port)
}

pub fn start(app: &AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let token = new_token().map_err(|e| format!("No random source: {e}"))?;
    let data_dir = app.path().app_data_dir()?;
    std::fs::create_dir_all(&data_dir)?;

    let mut command = app
        .shell()
        .sidecar("burrow-engine")?
        .args(["--data-dir", &data_dir.to_string_lossy()])
        .env("BURROW_TOKEN", &token);
    // The model servers (llama-server) ship next to the app's executable, like
    // the engine itself; the engine looks for them in BURROW_BIN_DIR.
    if let Some(dir) = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
    {
        command = command.env("BURROW_BIN_DIR", dir);
    }
    // The network gate only lets update checks reach this build's own feed.
    let hosts = crate::updates::feed_hosts(&crate::updates::feed_urls(app));
    if !hosts.is_empty() {
        command = command.env("BURROW_UPDATE_HOSTS", hosts);
    }
    let (mut rx, child) = command.spawn()?;

    let state = app.state::<EngineState>();
    *state.child.lock().expect("engine lock") = Some(child);

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let state = handle.state::<EngineState>();
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(bytes) => {
                    let line = String::from_utf8_lossy(&bytes);
                    if let Some(port) = parse_ready(&line) {
                        state.set(Status::Ready(EngineInfo {
                            port,
                            token: token.clone(),
                        }));
                    }
                }
                CommandEvent::Stderr(bytes) => {
                    eprintln!("[engine] {}", String::from_utf8_lossy(&bytes).trim_end());
                }
                CommandEvent::Terminated(payload) => {
                    state.set(Status::Failed(format!(
                        "The engine stopped (exit code {:?})",
                        payload.code
                    )));
                    break;
                }
                _ => {}
            }
        }
    });
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_ready_line() {
        assert_eq!(parse_ready("{\"event\": \"ready\", \"port\": 51234}\n"), Some(51234));
        assert_eq!(parse_ready("{\"event\": \"log\", \"port\": 1}"), None);
        assert_eq!(parse_ready("INFO started"), None);
    }

    #[test]
    fn tokens_are_long_and_fresh() {
        let a = new_token().unwrap();
        let b = new_token().unwrap();
        assert_eq!(a.len(), 64);
        assert_ne!(a, b);
    }
}
