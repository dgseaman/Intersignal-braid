# Braid 2.6.1 (engineering beta)

- Expanded the ordinary-chat history ceiling from 6 to 24 completed turns, retaining the 12,000-byte bound and exact omission review.
- Preserve history across verified additive memory operations without relaxing revocation, revision, source verification, or stale-request checks.
- Disclose the Folio Connect view-count request to readers.
- Clarify Ollama embedding dependency and on-disk key protection; fix preview app MCP setup path.
- Browser tests use callable evaluation under the existing CSP and wait for asynchronous settings/credential state.

Observe's experimental design and batch CLI, adaptive token budgets, portable embedding providers and OS-keychain migration are not included. This patch is a Python engineering beta; no new native installers or notarized application are claimed.
