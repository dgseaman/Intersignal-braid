# Braid 2.2.0 — source and release guide

Braid 2.2 adds named memory containers, complete reviewed container portability, memory search, an exact selected-context meter, and protection for unsent chat and memory edits. Local model chat, its existing text effect, Channels, human review, rig handoffs, Connections, and Folio retain their established workflows.

Start from source with a dependency environment matching `pyproject.toml`:

```sh
python -m braid_client.preview20 --profile /absolute/new/braid-2.2-profile --port 0 --open
```

The internal module name is retained for compatibility. Source defaults to `.braid-2.2/`; the native app defaults to a separate Braid 2.2 data folder. Fresh profiles have no rigs, MCP grants, sample content, or active receiver. A browser close does not stop the backend; use the app's Quit control.

Older stable profiles and nonempty unmarked folders are refused. Explicitly chosen marked 2.0/2.1 profiles remain compatible after closing the old process and backing up the whole profile, including its identity. Existing capsules become unfiled; their contents and selection remain intact. Opening 2.2 does not migrate a default 2.1 profile automatically.

See [memory containers](docs/2.2/MEMORY_CONTAINERS.md) for grouping, file formats, limits, and permissions. Container files carry all of their capsules. Import requires review and confirmation, creates new local identities, and starts with inclusion off.

Run `python -m pytest tests folio_tests -q -rs`. The existing address-change test requires host support for binding 127.0.0.2; report the baseline host limitation if it recurs. Build and exact qualification evidence are described in `packaging/public/BUILD.md` and `packaging/public/TEST_RESULTS.md`. Previous qualification does not qualify a new artifact. Windows/Linux launchers require Python; target execution is untested for 2.2.
