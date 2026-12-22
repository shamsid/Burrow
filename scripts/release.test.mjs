// node --test scripts/release.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  baseUrlFrom,
  checkPublicKey,
  manifest,
  missing,
  pickFiles,
  releaseConfig,
  versionFrom,
} from "./release.mjs";

const b64 = (s) => Buffer.from(s).toString("base64");
const PUB = b64("untrusted comment: minisign public key: ABC\nRWQ...\n");
const SECRET = b64("untrusted comment: rsign encrypted secret key\nRWR...\n");
const ENV = {
  CI_COMMIT_TAG: "v0.2.0",
  UPDATE_BASE_URL: "https://updates.example.com/burrow/",
  TAURI_UPDATER_PUBKEY: PUB,
};

test("versions come from v1.2.3 tags", () => {
  assert.equal(versionFrom("v0.2.0"), "0.2.0");
  assert.equal(versionFrom("v1.0.0-beta.1"), "1.0.0-beta.1");
  assert.throws(() => versionFrom("release-2"));
  assert.throws(() => versionFrom(undefined));
});

test("the update address must be https with no query", () => {
  assert.equal(baseUrlFrom("https://updates.example.com/burrow/"), "https://updates.example.com/burrow");
  assert.throws(() => baseUrlFrom("http://updates.example.com"));
  assert.throws(() => baseUrlFrom("https://updates.example.com/?x=1"));
  assert.throws(() => baseUrlFrom(""));
});

test("the private update key is refused where the public one goes", () => {
  assert.equal(checkPublicKey(PUB), PUB);
  assert.throws(() => checkPublicKey(SECRET), /private key/);
  assert.throws(() => checkPublicKey("hello"));
});

test("each platform needs its own signing settings", () => {
  assert.deepEqual(missing(ENV), []);
  assert.deepEqual(missing(ENV, "windows-x86_64"), ["TAURI_SIGNING_PRIVATE_KEY", "WINDOWS_SIGN_COMMAND"]);
  assert.ok(missing(ENV, "darwin-aarch64").includes("APPLE_CERTIFICATE"));
  assert.throws(() => missing(ENV, "linux-x86_64"));
});

test("the release config adds the feed, the key and per-user Windows installs", () => {
  const config = releaseConfig({ ...ENV, WINDOWS_SIGN_COMMAND: "sign-it %1" });
  assert.equal(config.version, "0.2.0");
  assert.equal(config.bundle.createUpdaterArtifacts, true);
  assert.equal(config.bundle.windows.nsis.installMode, "currentUser");
  assert.equal(config.bundle.windows.signCommand, "sign-it %1");
  assert.deepEqual(config.plugins.updater.endpoints, ["https://updates.example.com/burrow/stable/latest.json"]);
  assert.equal(config.plugins.updater.requireSignedVersion, true);
  assert.throws(() => releaseConfig({ ...ENV, WINDOWS_SIGN_COMMAND: "sign-it" }), /%1/);
  assert.equal(releaseConfig({ ...ENV, UPDATE_CHANNEL: "beta" }).plugins.updater.endpoints[0].endsWith("/beta/latest.json"), true);
});

test("each build ships its installer and its signed update file", () => {
  assert.deepEqual(
    pickFiles("darwin-aarch64", ["Burrow.app.tar.gz", "Burrow.app.tar.gz.sig", "Burrow_0.2.0_aarch64.dmg", "Burrow.app"]),
    { update: "Burrow.app.tar.gz", signature: "Burrow.app.tar.gz.sig", installer: "Burrow_0.2.0_aarch64.dmg" },
  );
  assert.deepEqual(pickFiles("windows-x86_64", ["Burrow_0.2.0_x64-setup.exe", "Burrow_0.2.0_x64-setup.exe.sig"]), {
    update: "Burrow_0.2.0_x64-setup.exe",
    signature: "Burrow_0.2.0_x64-setup.exe.sig",
    installer: "Burrow_0.2.0_x64-setup.exe",
  });
  assert.throws(() => pickFiles("windows-x86_64", ["Burrow_0.2.0_x64-setup.exe"]), /no \.sig/);
});

test("latest.json points every platform at the same server", () => {
  const latest = manifest({
    version: "0.2.0",
    notes: "Faster search",
    pubDate: "2026-12-18T00:00:00.000Z",
    base: "https://updates.example.com",
    channel: "stable",
    builds: { "windows-x86_64": { update: "Burrow_0.2.0_x64-setup.exe", signature: "SIG" } },
  });
  assert.deepEqual(latest, {
    version: "0.2.0",
    notes: "Faster search",
    pub_date: "2026-12-18T00:00:00.000Z",
    platforms: {
      "windows-x86_64": {
        signature: "SIG",
        url: "https://updates.example.com/stable/0.2.0/windows-x86_64/Burrow_0.2.0_x64-setup.exe",
      },
    },
  });
});
