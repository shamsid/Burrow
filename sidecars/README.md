# Sidecars

Scripts that fetch prebuilt `llama-server` binaries and build the frozen engine (PyInstaller, Nuitka as fallback), then name each file with its Rust target triple as Tauri requires:

- `aarch64-apple-darwin`
- `x86_64-apple-darwin`
- `x86_64-pc-windows-msvc`
- `x86_64-unknown-linux-gnu`

Output goes to `apps/desktop/src-tauri/binaries/`, which is not committed.

On Apple silicon the chat role can also run on `mlx_lm.server`; embedding and reranking stay on llama.cpp.
