#!/usr/bin/env node
// Release helpers for the signed installers and the update feed (M1-22, M1-23).
// The release pipeline in .gitlab-ci.yml runs these; nothing here holds a secret.
//
//   node scripts/release.mjs check [--platform P]   are the release settings there?
//   node scripts/release.mjs config                 write src-tauri/tauri.release.conf.json
//   node scripts/release.mjs collect --platform P --target T
//                                                   copy one build's files into release/P/
//   node scripts/release.mjs feed                   build public/ from release/:
//                                                   installers, update files and latest.json
//
// Settings come from CI variables (see docs/releasing.md):
//   CI_COMMIT_TAG          v1.2.3, the version to build
//   UPDATE_BASE_URL        https address the public/ folder is served from
//   UPDATE_CHANNEL         feed folder, "stable" unless set
//   TAURI_UPDATER_PUBKEY   public half of the update signing key
//   TAURI_SIGNING_PRIVATE_KEY, TAURI_SIGNING_PRIVATE_KEY_PASSWORD   read by Tauri itself
//   APPLE_CERTIFICATE, APPLE_CERTIFICATE_PASSWORD, APPLE_API_ISSUER, APPLE_API_KEY,
//   APPLE_API_KEY_PATH     read by Tauri itself on macOS
//   WINDOWS_SIGN_COMMAND   signs each Windows program; must contain %1

import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const TAURI_DIR = join(ROOT, "apps/desktop/src-tauri");

/** Tauri's names for the platforms in latest.json. */
export const PLATFORMS = {
  "darwin-aarch64": { os: "macos", target: "aarch64-apple-darwin" },
  "darwin-x86_64": { os: "macos", target: "x86_64-apple-darwin" },
  "windows-x86_64": { os: "windows", target: "x86_64-pc-windows-msvc" },
};

const SEMVER = /^(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.-]+)?$/;

export function versionFrom(tag) {
  const version = String(tag ?? "").replace(/^v/, "");
  if (!SEMVER.test(version)) throw new Error(`The tag must look like v1.2.3, not "${tag ?? ""}"`);
  return version;
}

export function baseUrlFrom(raw) {
  let url;
  try {
    url = new URL(String(raw ?? ""));
  } catch {
    throw new Error("UPDATE_BASE_URL must be the https address the update files are served from");
  }
  if (url.protocol !== "https:") throw new Error("UPDATE_BASE_URL must start with https://");
  if (url.search || url.hash) throw new Error("UPDATE_BASE_URL can't have a ? or # part");
  return url.href.replace(/\/+$/, "");
}

export function channelFrom(raw) {
  const channel = raw || "stable";
  if (!/^[a-z][a-z0-9-]{0,31}$/.test(channel)) throw new Error(`Unknown update channel "${channel}"`);
  return channel;
}

/** The public key is minisign text, base64 encoded, as `tauri signer generate` prints it. */
export function checkPublicKey(raw) {
  const text = Buffer.from(String(raw ?? "").trim(), "base64").toString("utf8");
  if (/secret key/i.test(text)) {
    throw new Error("TAURI_UPDATER_PUBKEY holds the private key. Use the .pub file's contents.");
  }
  if (!/public key/i.test(text)) {
    throw new Error("TAURI_UPDATER_PUBKEY must be the contents of the .pub file from `tauri signer generate`");
  }
  return String(raw).trim();
}

export function missing(env, platform) {
  const need = ["UPDATE_BASE_URL", "TAURI_UPDATER_PUBKEY"];
  if (platform) need.push("TAURI_SIGNING_PRIVATE_KEY");
  const os = platform ? PLATFORMS[platform]?.os : undefined;
  if (platform && !os) throw new Error(`Unknown platform "${platform}"`);
  if (os === "macos") {
    need.push("APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_API_ISSUER", "APPLE_API_KEY", "APPLE_API_KEY_PATH");
  }
  if (os === "windows") need.push("WINDOWS_SIGN_COMMAND");
  return need.filter((name) => !env[name]);
}

/** The settings a release build adds on top of tauri.conf.json. */
export function releaseConfig(env) {
  const version = versionFrom(env.CI_COMMIT_TAG ?? env.BURROW_VERSION);
  const base = baseUrlFrom(env.UPDATE_BASE_URL);
  const channel = channelFrom(env.UPDATE_CHANNEL);
  const windows = { nsis: { installMode: "currentUser" } };
  if (env.WINDOWS_SIGN_COMMAND) {
    if (!env.WINDOWS_SIGN_COMMAND.includes("%1")) {
      throw new Error("WINDOWS_SIGN_COMMAND must contain %1 where the file to sign goes");
    }
    windows.signCommand = env.WINDOWS_SIGN_COMMAND;
  }
  return {
    version,
    bundle: {
      createUpdaterArtifacts: true,
      macOS: { entitlements: "Entitlements.plist" },
      windows,
    },
    plugins: {
      updater: {
        endpoints: [`${base}/${channel}/latest.json`],
        pubkey: checkPublicKey(env.TAURI_UPDATER_PUBKEY),
        requireSignedVersion: true,
        windows: { installMode: "passive" },
      },
    },
  };
}

/** Which of a build's files to ship: the installer, and the update file with its signature. */
export function pickFiles(platform, names) {
  const os = PLATFORMS[platform]?.os;
  if (!os) throw new Error(`Unknown platform "${platform}"`);
  const isUpdate = os === "macos" ? (n) => n.endsWith(".app.tar.gz") : (n) => n.endsWith("-setup.exe");
  const update = names.filter(isUpdate);
  const installer = names.filter((n) => (os === "macos" ? n.endsWith(".dmg") : n.endsWith("-setup.exe")));
  if (update.length !== 1) throw new Error(`Expected one update file for ${platform}, found ${update.length}`);
  if (!names.includes(`${update[0]}.sig`)) throw new Error(`${update[0]} has no .sig: is the update key set?`);
  if (installer.length !== 1) throw new Error(`Expected one installer for ${platform}, found ${installer.length}`);
  return { update: update[0], signature: `${update[0]}.sig`, installer: installer[0] };
}

/** latest.json in the shape Tauri's updater reads. */
export function manifest({ version, notes, pubDate, base, channel, builds }) {
  const platforms = {};
  for (const [platform, build] of Object.entries(builds)) {
    platforms[platform] = {
      signature: build.signature,
      url: `${base}/${channel}/${version}/${platform}/${encodeURIComponent(build.update)}`,
    };
  }
  return { version, notes, pub_date: pubDate, platforms };
}

function files(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

function arg(name) {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : undefined;
}

function main() {
  const command = process.argv[2];
  const env = process.env;
  if (command === "check") {
    const platform = arg("platform");
    const absent = missing(env, platform);
    if (absent.length) {
      throw new Error(`These CI variables aren't set: ${absent.join(", ")}. See docs/releasing.md.`);
    }
    releaseConfig(env); // the values make sense, too
    console.log(`Release settings are in place${platform ? ` for ${platform}` : ""}.`);
  } else if (command === "config") {
    const out = join(TAURI_DIR, "tauri.release.conf.json");
    writeFileSync(out, JSON.stringify(releaseConfig(env), null, 2) + "\n");
    console.log(`Wrote ${out}`);
  } else if (command === "collect") {
    const platform = arg("platform");
    const target = arg("target") ?? PLATFORMS[platform]?.target;
    const bundle = join(TAURI_DIR, "target", target, "release", "bundle");
    const all = files(bundle);
    const picked = pickFiles(platform, all.map((p) => basename(p)));
    const out = join(ROOT, "release", platform);
    mkdirSync(out, { recursive: true });
    for (const name of Object.values(picked)) {
      copyFileSync(all.find((p) => basename(p) === name), join(out, name));
    }
    console.log(`Collected ${Object.values(picked).join(", ")} into release/${platform}`);
  } else if (command === "feed") {
    const version = versionFrom(env.CI_COMMIT_TAG ?? env.BURROW_VERSION);
    const base = baseUrlFrom(env.UPDATE_BASE_URL);
    const channel = channelFrom(env.UPDATE_CHANNEL);
    const builds = {};
    for (const platform of Object.keys(PLATFORMS)) {
      const dir = join(ROOT, "release", platform);
      const picked = pickFiles(platform, files(dir).map((p) => basename(p)));
      const out = join(ROOT, "public", channel, version, platform);
      mkdirSync(out, { recursive: true });
      copyFileSync(join(dir, picked.update), join(out, picked.update));
      if (picked.installer !== picked.update) copyFileSync(join(dir, picked.installer), join(out, picked.installer));
      builds[platform] = { update: picked.update, signature: readFileSync(join(dir, picked.signature), "utf8").trim() };
    }
    const notes = env.CI_COMMIT_TAG_MESSAGE?.trim() || `Burrow ${version}`;
    const latest = manifest({ version, notes, pubDate: new Date().toISOString(), base, channel, builds });
    writeFileSync(join(ROOT, "public", channel, "latest.json"), JSON.stringify(latest, null, 2) + "\n");
    console.log(`Wrote public/${channel}/latest.json for ${version}`);
  } else {
    console.error("Usage: release.mjs check|config|collect|feed (see the top of this file)");
    process.exit(2);
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main();
  } catch (err) {
    console.error(err.message);
    process.exit(1);
  }
}
