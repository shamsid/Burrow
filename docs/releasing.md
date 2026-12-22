# Releasing Burrow

Tag a commit `v1.2.3` and the pipeline builds signed installers for macOS (Apple silicon and Intel) and Windows, plus the files the app updates from. Nothing reaches people until you press **publish-updates** (M1-22, M1-23).

## What the pipeline does

| Stage | Jobs | What happens |
| --- | --- | --- |
| check | `release-scripts`, `engine`, `screens`, `desktop-shell` | Tests and checks. Merge requests run only this stage. On a tag, `release-scripts` also checks every release setting below is there. |
| build | `macos-apple-silicon`, `macos-intel`, `windows` | Builds the engine with PyInstaller, then the app with Tauri. Tauri signs the app and every sidecar, notarises on macOS, and signs each update file with the update key. Output: `.dmg` files and a per-user Windows `-setup.exe` (no admin rights). |
| feed | `update-feed` | Puts the installers, update files and `latest.json` in `public/`, laid out as `stable/latest.json` and `stable/<version>/<platform>/<file>`. |
| publish | `publish-updates` (manual) | Uploads `public/` to the update bucket, `latest.json` last, so apps never see a version whose files aren't there yet. |

The version comes from the tag: `v0.2.0` builds Burrow 0.2.0. The tag's message becomes the release notes the app shows.

## How updates reach people

1. At start, when offline mode is turned off, and daily, the screens ask the engine's network gate whether an update check may go out. Offline mode on means no.
2. The first time, the app shows a notice: where it connects (the update server's host), and what it sends (the version, operating system and processor type). Nothing is fetched until the person presses **Allow update checks**. **Stop allowing** in Settings takes it back.
3. The shell fetches `latest.json`. If there's a newer version, the app offers **Restart and update**; it never restarts on its own.
4. Before downloading, the gate checks the download address too. The shell checks the download against the update public key, stops the engine, installs and restarts. The data folder isn't touched by the installer, and the engine backs up its database before any migration on first start of the new version.

The gate only allows the hosts in the feed address the app was built with, so the update files must be served from the same host as `latest.json`. `scripts/release.mjs` builds every address from `UPDATE_BASE_URL`, so they are.

## What only you can set up

Each of these is an account or a paid service, so it's yours to choose and sign up for. None of the keys below go in the repository.

1. **Apple Developer Program** (US$99 a year), as an organisation if you want the company name shown. Then:
   - a **Developer ID Application** certificate, exported from Keychain Access as a `.p12` with a password;
   - an **App Store Connect API key** with Developer access, for notarisation (Users and Access, Integrations). The `.p8` file can be downloaded once.
2. **A Windows code-signing service.** Two common choices:
   - **Azure Artifact Signing** (formerly Trusted Signing): a monthly fee, signs in the cloud, but only open to organisations and individuals in some countries;
   - a certificate from a certificate authority kept on a cloud key service (such as DigiCert KeyLocker or SSL.com eSigner), with that service's signing tool.
   Either way you end up with one command that signs a file, with `%1` where the file goes.
3. **Somewhere to serve the update files over https**: any S3-compatible bucket with public read on a domain you own, such as Cloudflare R2, Amazon S3 or Backblaze B2. Pick the address once: every installed copy checks that address, so changing it later needs one release that still serves the old one.
4. **macOS build machines.** GitLab's hosted macOS runners need a Premium or Ultimate plan on the group. The other way is to register your own Mac as a runner and set `MACOS_RUNNER_TAG` to its tag. Windows builds use GitLab's hosted Windows runners.
5. **The update signing key pair**, made on your own computer:

   ```bash
   npx tauri signer generate -w ~/.tauri/burrow-updates.key
   ```

   Keep the private key and its password somewhere safe outside the repository. If it's lost, installed copies can't take updates any more, and people have to reinstall.

## CI/CD variables

Set these in the project's **Settings > CI/CD > Variables**, **Protected** (so only protected tags see them) and **Masked** where GitLab allows it. Protect `v*` tags in **Settings > Repository > Protected tags**.

| Variable | Type | What goes in it |
| --- | --- | --- |
| `UPDATE_BASE_URL` | Variable | The https address the bucket is served at, such as `https://updates.example.com/burrow` |
| `TAURI_UPDATER_PUBKEY` | Variable | The contents of `burrow-updates.key.pub` (public, but set here so it can't drift) |
| `TAURI_SIGNING_PRIVATE_KEY` | Variable, masked | The contents of `burrow-updates.key` |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Variable, masked | Its password |
| `APPLE_CERTIFICATE` | Variable, masked | The `.p12`, base64: `openssl base64 -A -in cert.p12` |
| `APPLE_CERTIFICATE_PASSWORD` | Variable, masked | The `.p12` password |
| `APPLE_API_ISSUER` | Variable | Issuer ID from App Store Connect |
| `APPLE_API_KEY` | Variable | Key ID from App Store Connect |
| `APPLE_API_KEY_PATH` | **File** | The `.p8` file's contents |
| `WINDOWS_SIGN_COMMAND` | Variable | The signing command with `%1`, such as `artifact-signing-cli -e <endpoint> -a <account> -c <profile> -d Burrow %1` |
| `WINDOWS_SIGN_SETUP` | Variable (optional) | A PowerShell line that installs the signing tool on the runner |
| `UPDATE_S3_BUCKET` | Variable | The bucket name |
| `UPDATE_S3_ENDPOINT` | Variable (optional) | The S3 endpoint, for anything but Amazon S3 |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Variable, masked | A key that can write to that bucket only |
| `UPDATE_CHANNEL` | Variable (optional) | `stable` unless set; `beta` for test releases |

The signing service's own credentials (for example the Azure tenant, client ID and secret) go in as masked variables too, named as that tool expects.

## Make a release

```bash
git tag -a v0.2.0 -m "Faster search and fixes"
git push origin v0.2.0
```

Then, once the build jobs pass, download the installers from the `update-feed` job's artifacts and try them. Press **publish-updates** to put the version where installed copies will find it.

To try a release without reaching anyone, set `UPDATE_CHANNEL` to `beta` when you run that pipeline. Stable copies never read the beta feed, and the beta build checks the beta feed from then on.
