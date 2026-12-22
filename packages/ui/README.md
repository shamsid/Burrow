# Screens

One React and TypeScript codebase (Vite, TanStack Query) for every screen, used by the desktop shell. Built to the UI design in `docs/design/`.

Screens never read files or call models. They call the engine over HTTP with the session token, and the shell over Tauri commands.

## Run it in a browser

Start the engine with a fixed port and token, then the screens:

```bash
BURROW_TOKEN=dev-token burrow-engine --port 8765 --data-dir ./.burrow-data
npm run dev            # from the repo root, opens http://localhost:5173
```

Outside Tauri the screens use `VITE_ENGINE_URL` and `VITE_ENGINE_TOKEN`, which default to `http://127.0.0.1:8765` and `dev-token`. Inside Tauri they ask the shell with the `engine_info` command.

A browser can't hand over file paths, so there **Add files** and **Add folder** open a field for typing full paths. In the desktop app they open the system file dialogs, and files dropped anywhere on the window are added to the collection in view.

## Test and build

```bash
npm test               # Vitest
npm run build          # type-check and build to dist/
```

## Layout

| Path | What it holds |
| --- | --- |
| `src/styles/tokens.css` | Colour, type, spacing and motion tokens from the design, light and dark |
| `src/styles/base.css` | Shared components: buttons, cards, badges, switch, dialog, composer |
| `src/lib/` | Engine address, API client with the streamed answer reader, chat helpers (`chat.ts`), formatting, theme, file dialogs and drops (`files.ts`) |
| `src/components/` | Sidebar with the chat list, answer with citation buttons, source viewer, search panel, switch, fit badge, icons |
| `src/screens/` | Chat, Library, Models, Settings |

## Milestone 1 screens

Done as a first pass: sidebar, new-chat state, collections (add and delete), hardware check and model fit labels, settings with the offline switch.

Done for import (M1-01 to M1-05): Add files, Add folder, drag and drop, a progress card with Pause and Resume, a note when files wait for the search model, a collection filter, and a file table with Name, Pages, Status and Added, with the reason and Retry on failed files. The progress polls the engine every second while files are indexing and every five seconds otherwise.

Done for models (M1-12 to M1-15): the Models screen lists the chat models with fit label, size and one action each (Download, Try anyway… behind a warning for Too large, Pause with a progress bar, Resume, Retry, Use, Remove). A lost connection shows "Download paused at 2.4 of 6.6 GB" with Retry, a model that stops shows Restart model and Use a smaller model, and offline mode shows a notice with Turn off offline mode. The search models show whether they are downloaded and running. It polls every second while anything downloads or starts.

Done for search (M1-05 to M1-07, M1-10): a search box on the Library screen, scoped to the collection in view. Each result shows the file, the page or pages, the heading path and the start of the passage, with a Scanned badge for OCR text. When nothing answers, it says so and lists the closest passages, and it explains when the search or ranking model isn't running. The approved design has no separate search screen, so this box stays as a quick way to look up passages.

Done for chat (M1-08 to M1-11, M1-16): ask from the new-chat screen or the composer, with Enter to send and Shift+Enter for a new line. The composer picks the scope (all files or a collection) and the Whole document switch. Answers stream in as Markdown with a Stop button; while the model starts or searches, a line says which. Each `[n]` is a button that opens the source viewer, and the Sources list under the answer names the file, page and section, with an OCR text badge for scanned pages. The viewer shows the cited passage highlighted on its page ("Page 14 of 38 · Source 1 of 3"), with ‹ › to step through sources, Esc or ✕ to close, and Show in Library; under 1100 px it becomes a drawer. "Answer not found" lists the possibly related passages and offers Search all files instead. Notices say how many passages were left out because they didn't fit the model, and when a document was too long to send whole. Copy and Ask again sit under each answer. The sidebar lists chats under Today and Earlier, and a chat can be deleted from its header.

The viewer shows the page's text, not a picture of the page: rendering PDF pages comes with PDF.js. Open in default app waits for the shell's opener.

Done for chat history search (M1-17): a Search chats box above the chat list in the sidebar. Typing replaces the list with the chats that hold every word, best match first, each with a two-line snippet and the matched words marked. Esc clears the box and brings the list back.

Done for privacy (M1-18 to M1-21): before the first model download, a notice names where it goes (Hugging Face, `huggingface.co` and `hf.co`) and what it sends, with Cancel and Allow and download. Settings lists each place Burrow can connect, what it sends and whether it's allowed, with Stop allowing to see the notice again, and Recent connections shows what tried to leave, allowed or blocked. Deleting a collection says how many files and chats go with it before you confirm.

Done for updates (M1-23): in release builds, a card in the corner asks before the first update check, naming the update server and what it sends, with Not now and Allow update checks. When a newer version is out, the card offers Restart and update or Later, and never restarts by itself. Settings shows the installed version, whether it's up to date, and Check for updates. Offline mode stops every check (`lib/updates.ts`, `components/UpdateBanner.tsx`).

Milestone 1 screens are now all in place. M1-24 (everything in milestone 1 is free) needs no screen: there is no paywall or limit anywhere in the code.
