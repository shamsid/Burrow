# Contributing to Burrow

Thanks for helping. Bug reports, fixes and improvements to this milestone are all welcome.

## Before you start

- For a bug, open an issue with what you did, what you expected, what happened, your OS and Burrow's version (Settings shows it). Lines from the activity log help; it holds no document text, but read it before you paste it.
- For a new feature or a larger change, open an issue first so we can agree on the approach before you spend time on it.
- Security problems go through [SECURITY.md](SECURITY.md), not a public issue.

## Making a change

1. Set up your computer and run Burrow as the [developer guide](docs/developing.md) describes.
2. Make your change on a branch, with tests for engine and screen changes.
3. Run the same checks the pipeline runs (listed under "Run the tests" in the developer guide): the engine's pytest and ruff, the screens' type check, tests and build, and `cargo test` for the shell.
4. Open a merge request that says what changed and why, and how you checked it.

## Ground rules for the code

- **Only the engine touches documents.** The screens send paths and call the engine's HTTP API; they never read files or call models.
- **Every outgoing connection goes through the network gate** in `engine/src/burrow_engine/network.py`, with a purpose, a notice and the allowed hosts. Offline mode must keep blocking everything. A change that adds a new HTTP client elsewhere won't be merged.
- **No telemetry**, and nothing in logs that holds the words of documents, questions or answers.
- **Migrations only move forward.** Add a new numbered file in `engine/src/burrow_engine/storage/migrations/`; never edit one that has shipped.
- Keep the UI on the tokens in `packages/ui/src/styles/tokens.css` rather than new hex values.

## License of contributions

By opening a merge request you agree that your contribution is licensed under this repository's [LICENSE](LICENSE).
