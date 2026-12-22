# Desktop shell

Tauri 2 app that hosts the screens from `packages/ui` in a desktop window.

Owns: the window, starting and watching the engine sidecar, file dialogs and drops, and installing updates (M1-23).

## How start-up works now

1. The shell makes a random 256-bit session token (`src-tauri/src/engine.rs`).
2. It starts the `burrow-engine` sidecar with `--data-dir <app data folder>` and the token in `BURROW_TOKEN`.
3. The engine binds 127.0.0.1 on a free port and prints `{"event": "ready", "port": N}`.
4. The screens call the `engine_info` command, which waits up to 30 seconds for that line and returns the port and token.
5. The engine is stopped when the app exits.

The engine is started from Rust, so the webview gets no shell permissions. Its capability is `core:default` plus `dialog:allow-open`, for the Add files and Add folder dialogs. The dialog only returns paths: the engine reads the files, so the webview gets no file-system permission. Drag and drop uses Tauri's built-in window drop events.

The shell also sets `BURROW_BIN_DIR` to the folder of the app's own executable, where sidecars live, so the engine can find `llama-server` there.

Still to do: restart the engine up to 3 times if it exits, then show an error with a log export; and ship `llama-server` (CPU and Vulkan builds on Windows, Metal on macOS) in the bundle. Until then, install llama.cpp and put `llama-server` on `PATH`, or set `BURROW_LLAMA_SERVER` to its path.

## Updates (M1-23)

Release builds add a `plugins.updater` section (feed address and update public key) through `src-tauri/tauri.release.conf.json`, which `scripts/release.mjs config` writes in the release pipeline. Development builds have none, so the updater plugin isn't loaded and nothing is checked.

The shell's commands are `update_feed` (the feed address), `update_check` (fetch the feed) and `update_install` (download, check the signature, stop the engine, install, restart). The screens call them only after the engine's network gate says yes, so offline mode and the update notice apply. The shell gives the engine the feed's host names in `BURROW_UPDATE_HOSTS` so the gate allows nothing else. See [docs/releasing.md](../../docs/releasing.md) for signing and publishing.

## Run it

The [developer guide](../../docs/developing.md) covers this in more detail, including Windows, test installers and troubleshooting.

You need Rust (stable), Node 20+, Python 3.12 to 3.14 and the Tauri system packages for your OS (on Linux: `libwebkit2gtk-4.1-dev` and `librsvg2-dev`).

```bash
npm run app                                   # from the repo root: sets up .venv and the engine, then opens the window
```

By hand, without that command:

```bash
npm install                                   # from the repo root
python3.12 -m venv .venv
.venv/bin/python -m pip install -e "engine[dev]"
scripts/build-engine-sidecar.sh --dev         # wrapper that runs engine/ with .venv's Python
npm run desktop                               # starts Vite and the Tauri window
```

For a bundle, build the real sidecar first with `scripts/build-engine-sidecar.sh` (PyInstaller), then `npm run tauri -w @burrow/desktop -- build`.

Sidecars are listed under `bundle.externalBin` in `src-tauri/tauri.conf.json`, each file named with its target triple. `src-tauri/binaries/` is ignored by git.

The app icon is a placeholder: when `src-tauri/icons/icon.png` is missing, `build.rs` draws one (the burrow arch on the accent green), and wraps it in `icons/icon.ico`, which Windows builds need. To use the real mark, add it as `icons/icon.png` and run `npx tauri icon` to make the full icon set.

## Test

```bash
cd apps/desktop/src-tauri && cargo test
```
