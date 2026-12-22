# Security

Burrow handles private documents, so we take reports seriously.

## Reporting a problem

Please don't open a public issue for a security problem. Open a **confidential issue** in this project instead (tick "This issue is confidential" when you create it), so only the maintainers can read it.

Include what an attacker could do, the steps to reproduce it, and the version and OS you tested. We'll reply to say we've seen it, and keep you posted until it is fixed.

## What counts

Examples of what we want to hear about:

- Anything that sends document text, questions, answers or file names off the computer without the person allowing it, or while offline mode is on
- A way to reach the engine's API from another device, or without the session token
- Anything that lets a document, model file or update run code it shouldn't
- Update or model downloads that skip their signature or hash checks

## Supported versions

Fixes go into the latest release.
