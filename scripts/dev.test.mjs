// node --test scripts/dev.test.mjs
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import {
  bundlesFor,
  engineExtras,
  findBash,
  findLlamaServer,
  installerFiles,
  isDevWrapper,
  isStale,
  parsePythonVersion,
  pythonCandidates,
  pythonIsSupported,
  venvPython,
} from "./dev.mjs";

const scratch = () => mkdtempSync(join(tmpdir(), "burrow-dev-"));

test("each OS builds its own kind of installer", () => {
  assert.deepEqual(bundlesFor("darwin"), ["app", "dmg"]);
  assert.deepEqual(bundlesFor("win32"), ["nsis"]);
  assert.deepEqual(bundlesFor("linux"), ["deb"]);
  assert.throws(() => bundlesFor("aix"));
});

test("the environment's Python sits where each OS puts it", () => {
  assert.equal(venvPython("v", "win32"), join("v", "Scripts", "python.exe"));
  assert.equal(venvPython("v", "darwin"), join("v", "bin", "python"));
});

test("MLX is installed on Apple silicon only", () => {
  assert.equal(engineExtras("darwin", "arm64"), "dev,mlx");
  assert.equal(engineExtras("darwin", "x64"), "dev");
  assert.equal(engineExtras("win32", "x64"), "dev");
});

test("only Python 3.12 to 3.14 is used, since the engine's libraries have no builds for others", () => {
  assert.deepEqual(parsePythonVersion("3 12\n"), [3, 12]);
  assert.equal(parsePythonVersion(null), null);
  assert.equal(parsePythonVersion("Python was not found"), null);
  assert.ok(pythonIsSupported([3, 12]));
  assert.ok(pythonIsSupported([3, 13]));
  assert.ok(pythonIsSupported([3, 14]));
  assert.ok(!pythonIsSupported([3, 15]));
  assert.ok(!pythonIsSupported([3, 11]));
  assert.ok(!pythonIsSupported([4, 0]));
  assert.ok(!pythonIsSupported(null));
});

test("exact Python versions are tried before the plain python3", () => {
  assert.deepEqual(pythonCandidates("darwin", {}).map(([cmd]) => cmd), ["python3.12", "python3.13", "python3.14", "python3", "python"]);
  assert.deepEqual(pythonCandidates("win32", {})[0], ["py", ["-3.12"]]);
  assert.deepEqual(pythonCandidates("darwin", { PYTHON: "/opt/py" }), [["/opt/py", []]]);
});

test("a target is stale when it is missing or older than a source", () => {
  const dir = scratch();
  const src = join(dir, "src");
  mkdirSync(src);
  writeFileSync(join(src, "a.py"), "x");
  const target = join(dir, "engine.exe");
  assert.ok(isStale(target, [src]));
  writeFileSync(target, "bin");
  const old = new Date(Date.now() - 60_000);
  utimesSync(join(src, "a.py"), old, old);
  assert.ok(!isStale(target, [src]));
  writeFileSync(join(src, "b.py"), "y");
  utimesSync(target, old, old);
  assert.ok(isStale(target, [src]));
});

test("the development wrapper is told apart from a built engine", () => {
  const dir = scratch();
  writeFileSync(join(dir, "wrapper"), "#!/usr/bin/env bash\nexec python\n");
  writeFileSync(join(dir, "program"), Buffer.from([0x7f, 0x45, 0x4c, 0x46]));
  assert.ok(isDevWrapper(join(dir, "wrapper")));
  assert.ok(!isDevWrapper(join(dir, "program")));
  assert.ok(!isDevWrapper(join(dir, "missing")));
});

test("on Windows only Git Bash is used, never a bare bash that may be WSL", () => {
  assert.equal(findBash("darwin"), "bash");
  const env = { ProgramFiles: "C:\\Program Files", LOCALAPPDATA: "C:\\Users\\a\\AppData\\Local" };
  const git = join("C:\\Program Files", "Git", "bin", "bash.exe");
  assert.equal(findBash("win32", env, (p) => p === git), git);
  assert.equal(findBash("win32", env, () => false), null);
});

test("only the installers are picked from the bundle folder", () => {
  const dir = scratch();
  mkdirSync(join(dir, "nsis"));
  writeFileSync(join(dir, "nsis", "Burrow_0.1.0_x64-setup.exe"), "");
  writeFileSync(join(dir, "nsis", "Burrow_0.1.0_x64-setup.exe.sig"), "");
  mkdirSync(join(dir, "deb"));
  writeFileSync(join(dir, "deb", "Burrow_0.1.0_amd64.deb"), "");
  assert.deepEqual(installerFiles(dir, "win32"), [join(dir, "nsis", "Burrow_0.1.0_x64-setup.exe")]);
  assert.deepEqual(installerFiles(dir, "linux"), [join(dir, "deb", "Burrow_0.1.0_amd64.deb")]);
  assert.deepEqual(installerFiles(dir, "darwin"), []);
});

test("llama-server is found where the engine looks, Homebrew included on a Mac", () => {
  const brew = join("/opt/homebrew/bin", "llama-server");
  const onlyBrew = (p) => p === brew;
  assert.equal(findLlamaServer("darwin", { PATH: "/usr/bin:/bin" }, onlyBrew), brew);
  assert.equal(findLlamaServer("linux", { PATH: "/usr/bin:/bin" }, onlyBrew), null);
  assert.equal(findLlamaServer("linux", { PATH: "/usr/bin:/opt/llama" }, (p) => p === join("/opt/llama", "llama-server")), join("/opt/llama", "llama-server"));
  assert.equal(findLlamaServer("win32", { Path: "C:\\llama" }, (p) => p === join("C:\\llama", "llama-server.exe")), join("C:\\llama", "llama-server.exe"));
  assert.equal(findLlamaServer("darwin", { BURROW_LLAMA_SERVER: "/x/llama-server", PATH: "" }, () => false), null);
  assert.equal(findLlamaServer("darwin", { BURROW_LLAMA_SERVER: "/x/llama-server" }, (p) => p === "/x/llama-server"), "/x/llama-server");
});
