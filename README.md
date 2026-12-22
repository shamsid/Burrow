# Burrow

Private, offline chat with your own documents. Burrow reads your files on your own computer, answers questions about them with a local model, and shows exactly which page each answer came from. Nothing leaves the machine unless you allow it.

This repository is the first milestone of Burrow: a complete desktop app for one person on one computer.

## What it does

- Imports PDFs, Word files, Markdown and plain text, with OCR for scanned pages
- Searches with keywords and meaning together, then reranks the results
- Answers with numbered citations that open the source page
- Downloads local models sized to your computer, and resumes a download after a dropped connection
- Starts in offline mode, which blocks every outgoing connection, and asks before anything leaves the computer
- Keeps a searchable history of your chats
- Ships as signed installers for macOS and Windows, with automatic updates that always ask first

## Develop

With Python 3.12 to 3.14, Node.js 22 and Rust installed, two commands do the rest:

```bash
npm run app          # set up, then open Burrow in development mode
npm run installer    # build an unsigned test installer for this computer into installers/
```

To find your way around the code, run parts of Burrow on their own, build a test installer for macOS or Windows by hand, or fix a broken setup, read the [developer guide](docs/developing.md). How the parts fit together is in [architecture](docs/architecture.md), and the tables are in [database](docs/database.md).

## Stack

| Part | Language | Main libraries |
| --- | --- | --- |
| Desktop shell | Rust (thin) | Tauri 2 |
| Screens | TypeScript | React, Vite, TanStack Query |
| Engine | Python 3.12 | FastAPI, Docling, RapidOCR, LanceDB, SQLite |
| Model servers | C++ | llama.cpp `llama-server`; MLX (`mlx_lm.server`) for chat on Apple silicon |

The engine is the only part that touches document content. The screens and the shell talk to it over HTTP on 127.0.0.1 with a per-session token.

## Repository layout

```
burrow/
├── apps/desktop/         Tauri 2 shell: window, starting the engine, updates
├── packages/ui/          React screens
├── engine/               Python engine: import, search, chat, models, the network gate
├── models/catalogue/     Notes on the model catalogue
├── sidecars/             Notes on the engine and llama.cpp sidecar builds
├── eval/                 Retrieval and answer test set
├── scripts/              Developer and release scripts
└── docs/                 Architecture, database, developer guide, releasing, UI design
```

## Default models

- Chat: Qwen 3.5 4B on 8 GB machines, Qwen 3.5 9B on 16 GB
- Embeddings: Qwen3-Embedding-0.6B
- Reranker: Qwen3-Reranker-0.6B

Models are not bundled. They download from Hugging Face on first use, after you allow it, and are checked against their hash.

## Contributing

Bug reports and merge requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first. To report a security problem privately, see [SECURITY.md](SECURITY.md).

## License

Burrow is licensed under the [Apache License 2.0](LICENSE). See also [NOTICE](NOTICE).
