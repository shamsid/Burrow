# Developing Burrow

This guide is for anyone new to the code. It explains how the pieces fit, how to run Burrow on your own computer, how to build an unsigned test installer on macOS and Windows, and what to do when something goes wrong.

Signed installers and the update feed are built by the release pipeline, not by hand. See [releasing.md](releasing.md) for those.

## How the code fits together

Burrow is three programs that run on the user's computer:

| Part | Folder | Language | What it does |
| --- | --- | --- | --- |
| Screens | `packages/ui` | TypeScript, React | Every window the user sees. Talks only to the engine, over HTTP. |
| Desktop shell | `apps/desktop` | Rust, Tauri 2 | The app window. Starts the engine, hands the screens its address and token, installs updates. |
| Engine | `engine` | Python 3.12 to 3.14, FastAPI | Everything that touches documents and models: import, search, chat, model downloads, the network gate. |

The engine in turn starts local model servers: llama.cpp's `llama-server` for embeddings, reranking and chat, or MLX for chat on Apple silicon.

When the app starts:

1. The shell makes a random session token and starts the engine sidecar with `--data-dir <app data folder>` and `BURROW_TOKEN`.
2. The engine binds 127.0.0.1 on a free port and prints `{"event": "ready", "port": N}`.
3. The screens ask the shell for the port and token (the `engine_info` command), then call the engine directly with `Authorization: Bearer <token>`.

Only the engine reads document content. The screens send file paths, never file bytes. Every outgoing connection goes through the engine's network gate (`engine/src/burrow_engine/network.py`), which offline mode closes.

### Where to find things

| You want to change | Look in |
| --- | --- |
| A screen or component | `packages/ui/src/screens`, `packages/ui/src/components` |
| How the screens call the engine | `packages/ui/src/lib/api.ts`, `packages/ui/src/lib/engine.ts` |
| Colours, fonts, spacing | `packages/ui/src/styles/tokens.css` |
| An engine route | `engine/src/burrow_engine/api/` (one file per area) |
| File import, parsing, OCR, chunking | `engine/src/burrow_engine/ingest/` |
| Search and reranking | `engine/src/burrow_engine/search/` |
| Answers and citations | `engine/src/burrow_engine/chat/` |
| Model list, downloads, model servers | `engine/src/burrow_engine/catalogue.json`, `engine/src/burrow_engine/models/` |
| Database tables | `engine/src/burrow_engine/storage/migrations/` (add a new numbered file, never edit an old one) |
| Starting the engine, updates | `apps/desktop/src-tauri/src/engine.rs`, `apps/desktop/src-tauri/src/updates.rs` |
| App name, window, bundle settings | `apps/desktop/src-tauri/tauri.conf.json` |
| Building the engine sidecar | `scripts/build-engine-sidecar.sh` |
| CI and releases | `.gitlab-ci.yml`, `scripts/release.mjs` |
| Test installers on CircleCI | `.circleci/config.yml`: unsigned installers for macOS (Apple silicon), Windows and Ubuntu, in each job's Artifacts tab |

Each folder's README has more detail. The [engine README](../engine/README.md) has a table of every module. Feature IDs such as M1-04 in comments are listed in [architecture.md](architecture.md#feature-list).

## Set up your computer

You need these on every OS:

- **Python 3.12, 3.13 or 3.14.** 3.12 is what CI uses. Newer versions such as 3.15 don't work yet, because some of the engine's libraries (onnxruntime) don't publish builds for them.
- **Node.js 22** (20 works too) with npm
- **Rust**, stable, installed with [rustup](https://rustup.rs)
- **Git**

Then, by OS:

**macOS**

- Xcode Command Line Tools: `xcode-select --install`
- Python 3.12: `brew install python@3.12`. Homebrew's plain `python3` can be a newer version Burrow can't use yet; the commands below find `python3.12` by name.
- llama.cpp, for chat and file import: `brew install llama.cpp` (`npm run app` offers to do this for you)

**Windows 10 or 11**

- Microsoft C++ Build Tools, with the "Desktop development with C++" workload. Rust's installer offers to add them.
- WebView2, which Windows 10 and 11 already have.
- Git for Windows, which brings Git Bash. The sidecar build script is a Bash script, so run it from Git Bash.
- Python 3.12 from python.org, with "Add python.exe to PATH" ticked.
- Optional, for chat and file import in development: a `llama-server.exe` from llama.cpp's releases, with `BURROW_LLAMA_SERVER` set to its path.

**Linux** (useful for engine and screen work)

- `sudo apt install libwebkit2gtk-4.1-dev librsvg2-dev libayatana-appindicator3-dev build-essential`

## Quick start

With the tools above installed, two commands do everything else. Run them from the repo folder, in any terminal (on Windows, PowerShell is fine):

```bash
git clone <this repository's address>
cd burrow
npm run app          # set up, then open Burrow in development mode
npm run installer    # build an unsigned installer for this computer into installers/
```

Both commands set up what is missing each time they run, so they also work after you pull new code:

- npm packages, when a `package.json` changed
- `.venv`, a Python environment in the repo with the engine installed in editable mode (with MLX on Apple silicon). It is made with the first of `python3.12`, `python3.13`, `python3.14`, `python3` that is a supported version (on Windows, `py -3.12` and so on), and made again if it was made with another version. Nothing is installed into your system Python.
- the engine sidecar the app starts

`npm run app` also checks for llama.cpp's `llama-server`, which Burrow doesn't include yet. On a Mac with Homebrew it asks whether to run `brew install llama.cpp`; elsewhere it says where to get it. Burrow opens either way.

`npm run app` then starts the app with live reload, like `npm run desktop` below. On Windows it builds the engine into a program, and builds it again whenever engine code changed, which takes a few minutes.

`npm run installer` builds the engine program in its own environment, `.venv-build`, then the installer: a `.dmg` on macOS, a `-setup.exe` on Windows, a `.deb` on Linux. It copies the result into `installers/` and prints the path.

Add `-- --rebuild-engine` to either command to build the engine program again even when it looks up to date, for example `npm run installer -- --rebuild-engine`.

The rest of this guide is the same steps done by hand, for when you want only one part or need to see what went wrong. The commands are in `scripts/dev.mjs`.

## Get the code and install

```bash
git clone <this repository's address>
cd burrow
npm install                          # the screens and the Tauri CLI

python3.12 -m venv .venv             # on Windows: py -3.12 -m venv .venv
.venv/bin/python -m pip install -e "engine[dev]"
                                     # on Windows: .venv\Scripts\python -m pip install -e "engine[dev]"
```

Call the environment's Python by its path, as above, rather than activating it and typing `python`. Many Macs have a shell alias for `python`, and an alias runs the system Python even inside an active environment, which Homebrew then refuses with `externally-managed-environment`.

On an Apple silicon Mac, install `-e "engine[dev,mlx]"` instead if you want chat to run on MLX.

`-e` means editable: the engine runs from `engine/src`, so a code change takes effect the next time the engine starts.

## Run Burrow locally

There are three ways to run it. Pick the smallest one that covers what you are changing.

### 1. The engine on its own

For engine work. No window, just the API.

```bash
BURROW_TOKEN=dev-token .venv/bin/burrow-engine --port 8765 --data-dir ./.burrow-data
```

On Windows in PowerShell: `$env:BURROW_TOKEN="dev-token"; .venv\Scripts\burrow-engine --port 8765 --data-dir .\.burrow-data`

It prints `{"event": "ready", "port": 8765}` once it is listening. Check it:

```bash
curl http://127.0.0.1:8765/health
curl -H "Authorization: Bearer dev-token" http://127.0.0.1:8765/v1/system
```

`/health` needs no token. Every other route answers 401 without one.

### 2. The screens in a browser

For screen work. Fast reload, browser dev tools.

Start the engine as in step 1, with the token `dev-token` and port 8765. Then, in a second terminal:

```bash
npm run dev
```

Open http://localhost:5173. The screens look for the engine at http://127.0.0.1:8765 with the token `dev-token`. To use another port or token, start Vite with `VITE_ENGINE_URL` and `VITE_ENGINE_TOKEN` set. The engine already allows requests from `localhost:5173`.

Adding files and installing updates need the desktop shell, so they aren't available in a browser.

### 3. The full desktop app

For anything that touches the shell, or to see the real thing.

The shell starts the engine as a sidecar, so build that first.

On macOS and Linux, write a small wrapper that runs the engine from `engine/` with your Python. Engine changes then need no rebuild:

```bash
scripts/build-engine-sidecar.sh --dev     # uses .venv, and makes it if it's missing
npm run desktop                           # starts Vite and opens the Burrow window
```

On Windows the wrapper isn't possible, so build the real engine binary. Repeat this after each engine change (`npm run app` does this for you):

```bash
scripts/build-engine-sidecar.sh    # in Git Bash; builds in .venv-build; takes a few minutes
npm run desktop
```

The first `npm run desktop` compiles the Rust shell, which takes a few minutes. Later runs are quick. Screen changes reload in the window as you save. Rust changes rebuild and restart the app. Engine messages appear in the same terminal, marked `[engine]`.

Right-click in the window and choose Inspect for the web inspector (development builds only).

### Models

The app downloads models from the Models screen. Import, search and chat need `llama-server` to run them (or MLX for chat on Apple silicon). The engine looks for it in this order:

1. `BURROW_LLAMA_SERVER`, the full path to the program
2. `BURROW_BIN_DIR`, a folder (the shell sets this to the app's own folder)
3. `llama-server` on your `PATH`
4. On macOS, Homebrew's folders, `/opt/homebrew/bin` and `/usr/local/bin`, because an app opened from Finder doesn't get your terminal's `PATH`

Without it, everything else works, and the Models screen says the model server isn't installed.

### Environment variables

| Variable | Read by | What it does |
| --- | --- | --- |
| `BURROW_TOKEN` | engine | The session token. Required. The shell sets it; set it yourself when running the engine alone. |
| `BURROW_DATA_DIR` | engine | Data folder, when `--data-dir` isn't given |
| `BURROW_LLAMA_SERVER` | engine | Path to `llama-server` |
| `BURROW_BIN_DIR` | engine | Folder holding `llama-server` |
| `BURROW_DISABLE_MLX` | engine | Any value makes Apple silicon use llama.cpp for chat |
| `BURROW_LOG_LEVEL` | engine | How much goes in the activity log: `INFO` (the default) or `DEBUG` |
| `BURROW_EMBED_URL`, `BURROW_EMBED_MODEL` | engine | Use an embedding server you started yourself |
| `VITE_ENGINE_URL`, `VITE_ENGINE_TOKEN` | screens | The engine to call when the screens run in a browser |
| `BURROW_TARGET_TRIPLE` | sidecar script | Build the engine for another target, such as `x86_64-apple-darwin` |
| `PYTHON` | sidecar script, `npm run app` | A Python to use instead of the repo's own. For the sidecar script, a virtual environment's Python; by default it uses `.venv` for `--dev` and `.venv-build` for builds, and makes them. For `npm run app`, the Python 3.12 to 3.14 to make `.venv` with. |

### Where Burrow keeps its data

| How it runs | Folder |
| --- | --- |
| Desktop app on macOS | `~/Library/Application Support/com.hyderahq.burrow` |
| Desktop app on Windows | `%APPDATA%\com.hyderahq.burrow` |
| Desktop app on Linux | `~/.local/share/com.hyderahq.burrow` |
| Engine alone | the `--data-dir` you gave, else `BURROW_DATA_DIR`, else `~/Library/Application Support/Burrow`, `%APPDATA%\Burrow` or `~/.local/share/burrow` |

Inside are `app.db` (SQLite), `lance/` (search index), `files/` (parsed text and previews), `models/`, `backups/` (database copies taken before each migration) and `logs/`.

To start fresh, quit Burrow and delete that folder. Downloaded models are in it too, so you will download them again.

### The activity log

Everything the engine does goes in `logs/burrow.log` in the data folder: the engine starting and stopping, files imported or failing, model downloads, model servers starting and stopping, each search and chat answer with its timings, and every change the app asks for. On a Mac that is `~/Library/Application Support/com.hyderahq.burrow/logs/burrow.log`.

```bash
tail -f ~/Library/Application\ Support/com.hyderahq.burrow/logs/burrow.log
```

It rolls over at 5 MB and keeps the last five (`burrow.log.1` to `burrow.log.5`). It never holds the words of questions, answers, documents or searches, or the app's token. Warnings and errors also show as `[engine]` lines in the terminal. Set `BURROW_LOG_LEVEL=DEBUG` to log every read request too (the app polls for progress, so these are left out by default). Each model server's own output is beside it in `<role>-server.log`, such as `chat-server.log`.

## Run the tests

These are the same checks the merge request pipeline runs.

```bash
# Engine
cd engine && ../.venv/bin/python -m pytest && ../.venv/bin/ruff check . && cd ..   # Windows: ..\.venv\Scripts\python

# Screens
npm run typecheck -w @burrow/ui
npm test
npm run build

# Desktop shell (needs the engine sidecar file, so build it first)
cd apps/desktop/src-tauri && cargo test && cargo clippy --all-targets && cd ../../..

# Release scripts
node --test scripts/release.test.mjs scripts/dev.test.mjs
```

## Build a test installer

`npm run installer` does everything in this section for the computer it runs on. The steps below are what it runs.

These installers are unsigned and have no update feed, so they are for testing on your own computers only. Build each OS's installer on that OS. Builds go to `apps/desktop/src-tauri/target/release/bundle/`.

Use the real engine binary, not the `--dev` wrapper, because the wrapper points at your checkout and won't work on another computer.

Building the engine binary installs the engine as a normal package, which would replace an editable install. So the script builds in its own virtual environment, `.venv-build`, which it makes the first time, and `.venv` keeps running your code.

### macOS

```bash
scripts/build-engine-sidecar.sh
npm run tauri -w @burrow/desktop -- build --bundles app,dmg
```

You get `bundle/macos/Burrow.app` and `bundle/dmg/Burrow_<version>_<arch>.dmg`.

The build is for the Mac you build on. For an Intel build on an Apple silicon Mac, install Rust's `x86_64-apple-darwin` target and an Intel Python, then:

```bash
rustup target add x86_64-apple-darwin
arch -x86_64 env BURROW_TARGET_TRIPLE=x86_64-apple-darwin PYTHON=<python of a virtual environment made with an Intel Python 3.12> scripts/build-engine-sidecar.sh
npm run tauri -w @burrow/desktop -- build --target x86_64-apple-darwin --bundles app,dmg
```

That build goes to `target/x86_64-apple-darwin/release/bundle/` instead.

**Opening it on another Mac.** macOS blocks unsigned apps that were downloaded or copied over. Open the app once, then go to System Settings, Privacy & Security, and press Open Anyway next to the message about Burrow. Or, in Terminal, after copying it to Applications:

```bash
xattr -dr com.apple.quarantine /Applications/Burrow.app
```

On the Mac that built it, it opens normally.

### Windows

In Git Bash:

```bash
scripts/build-engine-sidecar.sh
npm run tauri -w @burrow/desktop -- build --bundles nsis
```

You get `bundle/nsis/Burrow_<version>_x64-setup.exe`. Tauri downloads the NSIS installer tools the first time, so that build needs internet.

**Opening it on another PC.** SmartScreen shows "Windows protected your PC" for an unsigned installer. Press More info, then Run anyway. Some company PCs block this entirely; use a signed build from the release pipeline there.

### Linux

```bash
scripts/build-engine-sidecar.sh
npm run tauri -w @burrow/desktop -- build --bundles deb
```

### Signed installers on CircleCI

Push a tag such as `v0.1.0`. In CircleCI, make a context called `signing` (Organization Settings, Contexts), limit who can use it, and add:

| Variable | What goes in it |
| --- | --- |
| `APPLE_CERTIFICATE` | Developer ID Application `.p12`, base64: `openssl base64 -A -in cert.p12` |
| `APPLE_CERTIFICATE_PASSWORD` | The `.p12` password |
| `APPLE_API_ISSUER`, `APPLE_API_KEY` | Issuer ID and Key ID of an App Store Connect API key |
| `APPLE_API_KEY_P8_BASE64` | That key's `.p8` file, base64: `openssl base64 -A -in AuthKey_KEYID.p8` |
| `WINDOWS_SIGN_COMMAND` | The signing command, with `%1` where the file goes |
| `WINDOWS_SIGN_SETUP` | Optional PowerShell line that installs the signing tool |

Add the signing service's own credentials too. [Releasing](releasing.md) says where each of these comes from. These builds have no automatic updates.

### What a test installer doesn't include yet

- `llama-server` isn't bundled yet (still to do in milestone 1). Install it on the test computer and put it on `PATH`, or the Models screen will say the model server isn't installed.
- The app icon is a placeholder drawn by `apps/desktop/src-tauri/build.rs`. To use the real mark, add it as `src-tauri/icons/icon.png` and run `npm run tauri -w @burrow/desktop -- icon src-tauri/icons/icon.png`.

## Troubleshooting

**`BURROW_TOKEN must be set by the desktop shell`**
You started the engine yourself without a token. Set `BURROW_TOKEN` as shown in "The engine on its own".

**The screens in the browser show an engine error, or requests fail with 401**
The engine isn't running, or its port or token differs from what the screens expect. The defaults are port 8765 and token `dev-token`; check `VITE_ENGINE_URL` and `VITE_ENGINE_TOKEN` if you changed them.

**`Port 5173 is already in use`**
Another Vite server is running, often from an earlier `npm run desktop`. The port is fixed because the shell and the engine expect it, so stop the other one. On macOS and Linux, `lsof -i :5173` shows what holds it; on Windows, `netstat -ano | findstr 5173`.

**`resource path binaries/burrow-engine-<triple> doesn't exist`**
The engine sidecar isn't built for this target. Run `scripts/build-engine-sidecar.sh --dev` (macOS, Linux) or `scripts/build-engine-sidecar.sh` (Windows). The file name must match your Rust target exactly; `rustc --print host-tuple` shows it.

**The window opens but says the engine took too long to start, or stopped**
Read the `[engine]` lines in the terminal. Common causes: the `--dev` wrapper was written with a Python that doesn't have the engine installed (run `scripts/build-engine-sidecar.sh --dev` again without `PYTHON` set, so it uses `.venv`), or a Python error in your engine change. Running the sidecar file by hand shows the same error: `BURROW_TOKEN=x apps/desktop/src-tauri/binaries/burrow-engine-<triple> --port 0`.

**`icons/icon.ico not found` on Windows**
`build.rs` writes `icons/icon.png` and `icons/icon.ico` when they are missing, so this shouldn't happen on a fresh clone. If it does, run `npm run tauri -w @burrow/desktop -- icon src-tauri/icons/icon.png` to make the full icon set.

**`Git Bash wasn't found` from `npm run app` or `npm run installer` on Windows**
The engine build script needs Git Bash, which comes with Git for Windows. The commands look for it in `Program Files\Git` and in `AppData\Local\Programs\Git`. Install Git for Windows, or run the manual steps from Git Bash.

**`Burrow needs Python 3.12 to 3.14`**
No supported Python was found; the message lists the versions it did find. On a Mac, `brew install python@3.12`. On Windows, install Python 3.12 from python.org. Or set `PYTHON` to the full path of a supported Python. Then run the command again; a `.venv` made with another version is made again.

**`error: externally-managed-environment` from pip**
pip ran with the system Python (Homebrew's, or a Linux distribution's), which refuses installs. Use the environment's Python by its path, `.venv/bin/python -m pip ...` (Windows: `.venv\Scripts\python`), not `python` or `pip` after activating: a shell alias for `python` still runs the system one. `npm run app` and the sidecar script always do this. Never pass `--break-system-packages`.

**`No matching distribution found for onnxruntime` (or another engine library)**
The environment was made with a Python that's too new, such as 3.15, and the library has no build for it yet. Delete `.venv` and make it again with Python 3.12: `rm -rf .venv && python3.12 -m venv .venv`, or just run `npm run app`, which does this for you.

**`burrow-engine` stopped picking up code changes**
Building the real sidecar with `PYTHON` pointing at `.venv` replaced the editable install. Run `.venv/bin/python -m pip install -e "engine[dev]"` again, and build without `PYTHON` set, so the script uses `.venv-build`.

**Models screen says the model server isn't installed**
Burrow doesn't include llama.cpp yet, so a reinstall doesn't fix this. On a Mac, `brew install llama.cpp` (or answer yes when `npm run app` asks), then quit and reopen Burrow. Elsewhere, install llama.cpp and put `llama-server` on `PATH`, or set `BURROW_LLAMA_SERVER`. See "Models" above.

**`Burrow blocked a download address` when downloading a model**
Hugging Face redirects each download, often more than once, and Burrow checks every address it is sent to: `huggingface.co`, `hf.co` and their subdomains are allowed. The message names the address that was blocked. If it names an empty address, your copy is older than the fix for this; pull the latest code.

**`The chat model stopped before answering`**
The rest of the message says why: an error from the chat server, or that it stopped mid-answer, with its log file. The chat server's log is `logs/chat-server.log` in the data folder (on a Mac, `~/Library/Application Support/com.hyderahq.burrow/logs/chat-server.log`); its last lines usually name the cause, such as running out of memory. To try the model outside Burrow, start llama-server by hand with the same file and settings, for example `llama-server -m "$HOME/Library/Application Support/com.hyderahq.burrow/models/qwen3.5-9b/gguf/Qwen3.5-9B-Q4_K_M.gguf" -c 16384 --jinja --port 8099`, and open http://127.0.0.1:8099 to chat with it.

**Chat says it couldn't find something that is in the document, like a statement's bank name**
Facts about a whole document rarely match the question's words, so search ranks every passage low. Burrow sends the nearest passages and each top file's first passage to the model anyway, and the answer carries a note to check it. For one or a few short files, turn on Whole document for the chat so the model reads all of it. The activity log shows how each answer was found.

**A model download or update check does nothing**
Offline mode may be on (Settings, Privacy), or the network notice hasn't been accepted. The engine's network log shows what was blocked: `GET /v1/network`.

**The Rust build fails on Windows with link errors**
The C++ Build Tools are missing or Rust is using the GNU toolchain. Install the "Desktop development with C++" workload and run `rustup default stable-msvc`.

**The Rust build fails on Linux about `webkit2gtk` or `javascriptcoregtk`**
Install the Linux packages listed under "Set up your computer".

**Something about the database after switching branches**
Migrations only move forward. If a branch you left added a migration, its tables stay in your data folder. Use a separate `--data-dir` per branch when you switch often, or delete the data folder to start fresh. The engine copies `app.db` into `backups/` before each migration.
