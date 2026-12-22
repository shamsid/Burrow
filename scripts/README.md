# Scripts

Developer scripts: setting up a dev environment, running the engine and screens together, and release helpers.

| Script | What it does |
| --- | --- |
| `build-engine-sidecar.sh` | Builds the engine into `apps/desktop/src-tauri/binaries/burrow-engine-<target triple>` with PyInstaller. `BURROW_TARGET_TRIPLE` builds for another target (an Intel Mac build on Apple silicon). `--dev` writes a small wrapper that runs `engine/` with your Python instead. |
| `release.mjs` | Release helpers for the pipeline: checks the release settings, writes the release Tauri config, collects each build's files and builds the update feed. `node --test scripts/release.test.mjs` tests it. See `docs/releasing.md`. |
| `pin-model-catalogue.py` | Checks every model file's size and hash in `catalogue.json` against Hugging Face and pins each repo to its current commit. Needs access to huggingface.co. |
