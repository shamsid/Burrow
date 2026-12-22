//! Automatic updates (M1-23).
//!
//! Release builds carry a `plugins.updater` section (endpoints and the
//! update signing public key), added by `scripts/release.mjs config`;
//! development builds have none, so the updater plugin is only registered
//! when that section is there.
//!
//! The shell never decides on its own to reach the network. The screens ask
//! the engine's network gate first (`POST /v1/updates/permission`), which
//! refuses while offline mode is on and until the person has allowed update
//! checks after the notice, and only then call `update_check`. Before
//! `update_install` downloads, the screens ask the gate again with the
//! download address. The engine is told the feed's host names through
//! `BURROW_UPDATE_HOSTS`, so the gate allows nothing else for updates.

use std::sync::Mutex;

use serde::Serialize;
use tauri::{AppHandle, Runtime, State, Url};
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::engine::EngineState;

/// The update found by the last check, kept until it is installed.
#[derive(Default)]
pub struct PendingUpdate(Mutex<Option<Update>>);

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateInfo {
    pub version: String,
    pub current_version: String,
    pub notes: Option<String>,
    pub download_url: String,
}

/// The update feed addresses this build was made with, if any.
pub fn feed_urls<R: Runtime>(app: &AppHandle<R>) -> Vec<Url> {
    endpoints_from(app.config().plugins.0.get("updater"))
}

fn endpoints_from(section: Option<&serde_json::Value>) -> Vec<Url> {
    section
        .and_then(|s| s.get("endpoints"))
        .and_then(|e| e.as_array())
        .map(|list| {
            list.iter()
                .filter_map(|v| v.as_str())
                .filter_map(|s| Url::parse(s).ok())
                .filter(|u| u.scheme() == "https")
                .collect()
        })
        .unwrap_or_default()
}

/// Host names of the feed, comma separated, for the engine's network gate.
pub fn feed_hosts(urls: &[Url]) -> String {
    let mut hosts: Vec<String> = urls
        .iter()
        .filter_map(|u| u.host_str().map(str::to_ascii_lowercase))
        .collect();
    hosts.dedup();
    hosts.join(",")
}

pub fn configured<R: Runtime>(app: &AppHandle<R>) -> bool {
    !feed_urls(app).is_empty()
}

/// The first feed address, for the screens to ask the network gate about.
#[tauri::command]
pub fn update_feed(app: AppHandle) -> Option<String> {
    feed_urls(&app).into_iter().next().map(|u| u.to_string())
}

#[tauri::command]
pub async fn update_check(
    app: AppHandle,
    pending: State<'_, PendingUpdate>,
) -> Result<Option<UpdateInfo>, String> {
    if !configured(&app) {
        return Ok(None);
    }
    let updater = app.updater().map_err(|e| e.to_string())?;
    let found = updater.check().await.map_err(|e| e.to_string())?;
    let info = found.as_ref().map(|u| UpdateInfo {
        version: u.version.clone(),
        current_version: u.current_version.clone(),
        notes: u.body.clone(),
        download_url: u.download_url.to_string(),
    });
    *pending.0.lock().expect("update lock") = found;
    Ok(info)
}

/// Downloads and installs the update found by the last check, then restarts.
/// The screens call this only after the person chose to restart.
#[tauri::command]
pub async fn update_install(
    app: AppHandle,
    pending: State<'_, PendingUpdate>,
    engine: State<'_, EngineState>,
) -> Result<(), String> {
    let update = pending
        .0
        .lock()
        .expect("update lock")
        .take()
        .ok_or("There's no update to install")?;
    // The download is checked against the update signing key before install.
    let bytes = update
        .download(|_, _| {}, || {})
        .await
        .map_err(|e| e.to_string())?;
    // Stop the engine first: its files are replaced, and on Windows the
    // installer can't overwrite a program that is running.
    engine.stop();
    update.install(bytes).map_err(|e| e.to_string())?;
    app.restart();
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn no_updater_section_means_no_feed() {
        assert!(endpoints_from(None).is_empty());
        assert!(endpoints_from(Some(&json!({ "pubkey": "x" }))).is_empty());
    }

    #[test]
    fn only_https_feeds_count() {
        let section = json!({ "endpoints": [
            "https://Updates.Example.com/stable/latest.json",
            "http://updates.example.com/stable/latest.json",
            "not a url",
            "https://updates.example.com/beta/latest.json"
        ]});
        let urls = endpoints_from(Some(&section));
        assert_eq!(urls.len(), 2);
        assert_eq!(feed_hosts(&urls), "updates.example.com");
    }
}
