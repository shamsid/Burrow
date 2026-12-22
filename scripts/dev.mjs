#!/usr/bin/env node
// One command each for running Burrow in development and for building a test
// installer, on macOS, Windows and Linux.
//
//   npm run app          set up whatever is missing, then open Burrow in development mode
//   npm run installer    build an unsigned installer for this computer into installers/
//
// Options:
//   --rebuild-engine     build the engine sidecar again even if it looks up to date
//
// Both commands set up what they need on the first run and after a change:
//   - npm packages, when a package.json is newer than node_modules
//   - .venv, a Python environment with the engine installed in editable mode
//   - the engine sidecar the desktop shell starts (scripts/build-engine-sidecar.sh)
// On macOS and Linux, development mode uses a small wrapper that runs engine/
// directly. Windows can't use a script as a sidecar, so there the engine is
// built into a program, and built again when engine code changes. Program
// builds use their own environment, .venv-build, so .venv stays editable.
//
// Signed installers come from the release pipeline, not from here: see
// docs/releasing.md. docs/developing.md has the steps these commands run.

import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline/promises";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const TAURI_DIR = join(ROOT, "apps/desktop/src-tauri");
// The engine's libraries publish builds for these Python versions only (onnxruntime
// has none for 3.15 yet). Keep in step with requires-python in engine/pyproject.toml.
export const PYTHON_VERSIONS = [[3, 12], [3, 13], [3, 14]];

/** The Python inside a virtual environment. */
export function venvPython(venv, platform = process.platform) {
  return platform === "win32" ? join(venv, "Scripts", "python.exe") : join(venv, "bin", "python");
}

/** Which installers Tauri builds on each OS. */
export function bundlesFor(platform) {
  const bundles = { darwin: ["app", "dmg"], win32: ["nsis"], linux: ["deb"] }[platform];
  if (!bundles) throw new Error(`Installers can't be built on ${platform}`);
  return bundles;
}

/** The files a person installs from, out of Tauri's bundle folder. */
export function installerFiles(bundleDir, platform) {
  const wanted = {
    darwin: [["dmg", ".dmg"]],
    win32: [["nsis", "-setup.exe"]],
    linux: [["deb", ".deb"]],
  }[platform];
  const found = [];
  for (const [folder, ending] of wanted ?? []) {
    const dir = join(bundleDir, folder);
    if (!existsSync(dir)) continue;
    for (const name of readdirSync(dir)) if (name.endsWith(ending)) found.push(join(dir, name));
  }
  return found;
}

/** The engine extras to install: MLX runs chat on Apple silicon. */
export function engineExtras(platform = process.platform, arch = process.arch) {
  return platform === "darwin" && arch === "arm64" ? "dev,mlx" : "dev";
}

/** "3 12" from Python, as [3, 12]; null if it isn't a version. */
export function parsePythonVersion(text) {
  const m = /^(\d+)\s+(\d+)/.exec(String(text).trim());
  return m ? [Number(m[1]), Number(m[2])] : null;
}

export function pythonIsSupported(version) {
  return Boolean(version) && PYTHON_VERSIONS.some(([major, minor]) => version[0] === major && version[1] === minor);
}

/** "3.12 to 3.14" */
export function supportedPythonText() {
  const first = PYTHON_VERSIONS[0].join(".");
  const last = PYTHON_VERSIONS[PYTHON_VERSIONS.length - 1].join(".");
  return `${first} to ${last}`;
}

/** The commands to try for a supported Python, the exact versions first. */
export function pythonCandidates(platform = process.platform, env = process.env) {
  if (env.PYTHON) return [[env.PYTHON, []]];
  if (platform === "win32") return [...PYTHON_VERSIONS.map((v) => ["py", [`-${v.join(".")}`]]), ["python", []]];
  return [...PYTHON_VERSIONS.map((v) => [`python${v.join(".")}`, []]), ["python3", []], ["python", []]];
}

/** Newest modification time of the files under each path (files or folders). */
export function newestChange(paths) {
  let newest = 0;
  const visit = (p) => {
    if (!existsSync(p)) return;
    const st = statSync(p);
    if (st.isDirectory()) {
      for (const name of readdirSync(p)) {
        if (name === "__pycache__" || name.startsWith(".")) continue;
        visit(join(p, name));
      }
    } else {
      newest = Math.max(newest, st.mtimeMs);
    }
  };
  paths.forEach(visit);
  return newest;
}

/** True when target is missing or older than any of the sources. */
export function isStale(target, sources) {
  if (!existsSync(target)) return true;
  return newestChange(sources) > statSync(target).mtimeMs;
}

/** The development wrapper is a script; a built engine is a program. */
export function isDevWrapper(file) {
  if (!existsSync(file)) return false;
  const head = readFileSync(file).subarray(0, 2).toString("latin1");
  return head === "#!";
}

/**
 * Bash for the sidecar script. On Windows this is Git Bash, found by path:
 * a plain "bash" there can be WSL's, which would build a Linux engine.
 */
export function findBash(platform = process.platform, env = process.env, exists = existsSync) {
  if (platform !== "win32") return "bash";
  const roots = [env.ProgramW6432, env.ProgramFiles, env["ProgramFiles(x86)"]].filter(Boolean);
  const candidates = roots.map((r) => join(r, "Git", "bin", "bash.exe"));
  if (env.LOCALAPPDATA) candidates.push(join(env.LOCALAPPDATA, "Programs", "Git", "bin", "bash.exe"));
  return candidates.find((c) => exists(c)) ?? null;
}

/**
 * llama-server, looked for where the engine looks: BURROW_LLAMA_SERVER, PATH,
 * then Homebrew's folders on macOS. Null when it isn't installed.
 */
export function findLlamaServer(platform = process.platform, env = process.env, exists = existsSync) {
  if (env.BURROW_LLAMA_SERVER) return exists(env.BURROW_LLAMA_SERVER) ? env.BURROW_LLAMA_SERVER : null;
  const exe = platform === "win32" ? "llama-server.exe" : "llama-server";
  const dirs = (env.PATH ?? env.Path ?? "").split(platform === "win32" ? ";" : ":").filter(Boolean);
  if (platform === "darwin") dirs.push("/opt/homebrew/bin", "/usr/local/bin");
  return dirs.map((d) => join(d, exe)).find((p) => exists(p)) ?? null;
}

// --- Running things -----------------------------------------------------------

function run(cmd, args, options = {}) {
  const result = spawnSync(cmd, args, { cwd: ROOT, stdio: "inherit", ...options });
  if (result.error) throw new Error(`Couldn't run ${cmd}: ${result.error.message}`);
  if (result.signal) process.exit(130); // stopped with Ctrl+C
  if (result.status !== 0) throw new Error(`${cmd} ${args.join(" ")} stopped with exit code ${result.status}`);
}

function output(cmd, args) {
  const result = spawnSync(cmd, args, { cwd: ROOT, encoding: "utf8" });
  return result.status === 0 ? result.stdout.trim() : null;
}

/** npm, run through Node itself so Windows needs no shell for npm.cmd. */
function npm(args) {
  const cli = process.env.npm_execpath;
  if (cli && /\.c?js$/.test(cli)) run(process.execPath, [cli, ...args]);
  else run(process.platform === "win32" ? "npm.cmd" : "npm", args, { shell: process.platform === "win32" });
}

function step(text) {
  console.log(`\n▸ ${text}`);
}

// --- Setup --------------------------------------------------------------------

const VERSION_PROBE = "import sys; print(sys.version_info[0], sys.version_info[1])";

function pythonVersion(cmd, pre = []) {
  return parsePythonVersion(output(cmd, [...pre, "-c", VERSION_PROBE]));
}

function findPython() {
  const seen = [];
  for (const [cmd, pre] of pythonCandidates()) {
    const version = pythonVersion(cmd, pre);
    if (pythonIsSupported(version)) return [cmd, pre];
    if (version) seen.push(`${[cmd, ...pre].join(" ")} is ${version.join(".")}`);
  }
  const found = seen.length ? ` (found: ${[...new Set(seen)].join(", ")})` : "";
  throw new Error(
    `Burrow needs Python ${supportedPythonText()}, and none was found${found}. ` +
      "On a Mac: brew install python@3.12. On Windows: install Python 3.12 from python.org. " +
      "Or set PYTHON to the full path of a supported Python.",
  );
}

function rustTriple() {
  const triple =
    output("rustc", ["--print", "host-tuple"]) ??
    output("rustc", ["-vV"])?.match(/^host: (.+)$/m)?.[1]?.trim();
  if (!triple) throw new Error("Rust wasn't found. Install it from https://rustup.rs and open a new terminal.");
  return triple;
}

function ensureNpmPackages() {
  const marker = join(ROOT, "node_modules", ".package-lock.json");
  const manifests = ["package.json", "packages/ui/package.json", "apps/desktop/package.json"].map((p) => join(ROOT, p));
  if (existsSync(join(ROOT, "node_modules/@tauri-apps/cli/package.json")) && !isStale(marker, manifests)) return;
  step("Installing npm packages");
  npm(["install", "--no-audit", "--no-fund"]);
  if (existsSync(marker)) utimesSync(marker, new Date(), new Date());
}

/** A virtual environment with a supported Python, made again if it was made with another version. */
function ensureVenv(name) {
  const venv = join(ROOT, name);
  const python = venvPython(venv);
  const version = existsSync(python) ? pythonVersion(python) : null;
  if (pythonIsSupported(version)) return python;
  const [cmd, pre] = findPython(); // before removing anything, so a failed search leaves .venv as it was
  if (existsSync(venv)) {
    step(`Removing ${name}: it was made with Python ${version?.join(".") ?? "that no longer runs"}, and Burrow needs ${supportedPythonText()}`);
    rmSync(venv, { recursive: true, force: true });
  }
  step(`Creating the Python environment ${name}`);
  run(cmd, [...pre, "-m", "venv", venv]);
  return python;
}

/** .venv with the engine installed in editable mode, reinstalled when its requirements change. */
function ensureDevEngine() {
  const python = ensureVenv(".venv");
  const extras = engineExtras();
  const stamp = join(ROOT, ".venv", ".burrow-engine");
  const current = existsSync(stamp) ? readFileSync(stamp, "utf8").trim() : null;
  if (current === extras && !isStale(stamp, [join(ROOT, "engine/pyproject.toml")])) return python;
  step(`Installing the engine into .venv (${extras})`);
  run(python, ["-m", "pip", "install", "--quiet", "--upgrade", "pip"]);
  run(python, ["-m", "pip", "install", "-e", `engine[${extras}]`]);
  writeFileSync(stamp, `${extras}\n`);
  return python;
}

function sidecarPath(triple) {
  const ext = triple.includes("windows") ? ".exe" : "";
  return join(TAURI_DIR, "binaries", `burrow-engine-${triple}${ext}`);
}

function runSidecarScript(python, args = []) {
  const bash = findBash();
  if (!bash) {
    throw new Error(
      "Git Bash wasn't found. Install Git for Windows (https://git-scm.com/download/win), which brings it.",
    );
  }
  run(bash, ["scripts/build-engine-sidecar.sh", ...args], { env: { ...process.env, PYTHON: python } });
}

/** The engine as a program, built in .venv-build when it is missing or older than the engine code. */
function ensureEngineProgram(triple, force) {
  const target = sidecarPath(triple);
  const sources = [join(ROOT, "engine/src"), join(ROOT, "engine/pyproject.toml"), join(ROOT, "scripts/build-engine-sidecar.sh")];
  if (!force && !isDevWrapper(target) && !isStale(target, sources)) {
    console.log(`\nThe engine program is up to date (${target}).`);
    return;
  }
  const python = ensureVenv(".venv-build");
  step("Building the engine program (this takes a few minutes)");
  runSidecarScript(python);
}

/** Yes or no from the person at the terminal; no when nobody is there to answer. */
async function confirm(question) {
  if (!process.stdin.isTTY || !process.stdout.isTTY) return false;
  const rl = createInterface({ input: process.stdin, output: process.stdout });
  try {
    return /^y(es)?$/i.test((await rl.question(`${question} [y/N] `)).trim());
  } finally {
    rl.close();
  }
}

const LLAMA_RELEASES = "https://github.com/ggml-org/llama.cpp/releases";

/**
 * Burrow doesn't bundle llama-server yet, and models can't run without it.
 * On a Mac with Homebrew, offer to install it; elsewhere, say how.
 */
async function ensureModelServer() {
  if (findLlamaServer()) return;
  console.log(
    "\nllama-server (from llama.cpp) isn't installed. Burrow doesn't include it yet, and models\n" +
      "can download but can't run without it.",
  );
  if (process.platform === "darwin" && output("brew", ["--version"])) {
    if (await confirm("Install it now with Homebrew (brew install llama.cpp)?")) {
      step("Installing llama.cpp with Homebrew");
      run("brew", ["install", "llama.cpp"]);
      return;
    }
    console.log("To install it later: brew install llama.cpp");
  } else if (process.platform === "darwin") {
    console.log(`Install Homebrew (https://brew.sh), then: brew install llama.cpp. Or download it from ${LLAMA_RELEASES}.`);
  } else {
    console.log(
      `Download llama.cpp for this computer from ${LLAMA_RELEASES}, and set BURROW_LLAMA_SERVER\n` +
        "to the full path of llama-server" + (process.platform === "win32" ? ".exe" : "") + ", or put its folder on PATH.",
    );
  }
  console.log("Burrow opens without it; the Models screen will say the model server isn't installed.");
}

// --- Commands -----------------------------------------------------------------

async function app(flags) {
  const triple = rustTriple();
  ensureNpmPackages();
  const python = ensureDevEngine();
  await ensureModelServer();
  if (process.platform === "win32") {
    ensureEngineProgram(triple, flags.has("--rebuild-engine"));
  } else {
    step("Writing the development engine wrapper");
    runSidecarScript(python, ["--dev"]);
  }
  step("Starting Burrow in development mode (the first start compiles the shell and takes a few minutes)");
  npm(["run", "desktop"]);
}

function installer(flags) {
  const bundles = bundlesFor(process.platform);
  const triple = rustTriple();
  ensureNpmPackages();
  ensureEngineProgram(triple, flags.has("--rebuild-engine"));
  step(`Building the installer (${bundles.join(", ")})`);
  npm(["run", "tauri", "-w", "@burrow/desktop", "--", "build", "--bundles", bundles.join(",")]);

  const built = installerFiles(join(TAURI_DIR, "target", "release", "bundle"), process.platform);
  if (built.length === 0) throw new Error("The build finished, but no installer was found in target/release/bundle.");
  const out = join(ROOT, "installers");
  mkdirSync(out, { recursive: true });
  console.log("\nInstallers (unsigned, for testing on your own computers):");
  for (const file of built) {
    const dest = join(out, file.split(/[\\/]/).pop());
    copyFileSync(file, dest);
    console.log(`  ${dest}`);
  }
  console.log("\nTo open one on another computer, see \"Build a test installer\" in docs/developing.md.");
  console.log("Burrow doesn't include llama-server yet, so install llama.cpp on the computer you test on.");
}

async function main() {
  const args = process.argv.slice(2);
  const command = args[0] && !args[0].startsWith("--") ? args.shift() : "app";
  const flags = new Set(args);
  if (command === "app") await app(flags);
  else if (command === "installer") installer(flags);
  else {
    console.error("Usage: node scripts/dev.mjs app|installer [--rebuild-engine] (see the top of this file)");
    process.exit(2);
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`\n${err.message}`);
    process.exit(1);
  });
}
