# Braid 2.6 Preview · Observe the observer.

2.6.1 engineering beta. No production release or signed installer is included. Use a fresh profile or a backed-up copy of a closed 2.6 preview profile. See BUILD.md for launch instructions.

## Quick start

Python 3.10–3.13; bring your own model server.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m braid_client.preview20 --profile .braid-2.6-preview --port 0 --open
```

On Windows (PowerShell), create the environment with `py -m venv .venv` and use `.\.venv\Scripts\python.exe` in place of `python`. To install a downloaded wheel instead of source, use `python -m pip install ./braid_client-2.6.1-py3-none-any.whl`. See [BUILD.md](BUILD.md) for native builds and [CHANGELOG.md](CHANGELOG.md) for this update.

### Observe

Open a Channel in Chat, choose a model, then select **Observe**. Signal flow replays a prepared turn. Cognitive history shows the context Braid selected. Neither view measures model attention.

In **Belief drift**, enter a proposition, optional evidence and two frames. Choose a preset or edit either frame. A → B → A′ repeats the baseline. Select **Repeat B as well** for B′. The server receives three or four independent requests at temperature zero. A 400 or 422 response can cause additional attempts without optional settings. Stop or close to disconnect. A remote server may continue computing if it ignores disconnection.

Confidence is self-reported. Optional OpenAI-compatible token probabilities describe the next token, not the truth of a claim. The receipt retains up to 2,048 reported tokens per run, excluding invalid entries and tokens over 128 UTF-8 bytes. Unscored text stays available.

**Download JSON** saves a local file even when clipboard access is blocked. **Copy JSON receipt** includes the input, server address, frames, raw responses (including any reasoning prefixes), ratings and digest. The digest identifies fixed inputs and does not authenticate an experiment. Treat receipts as sensitive. **Save to Channel memory** stores a summary with chat inclusion off and attaches the full receipt locally. Open it from Saved comparisons. Labels show local time, model, a short proposition and a six-character ID. With two or more receipts, type part of a label to filter it. Capsule exports and revision history contain the summary only. Deleting the capsule deletes the attachment permanently, even if the summary is restored. **Send to Folio** opens an unapproved local draft with a summary for review and retains the full receipt as private source. The endpoint, raw answers and evidence are excluded from the draft summary unless you placed them in a displayed field.

### Try Braid Drop

1. Create a Channel. For a specific mission, create a container in the Channel’s Memory tab.
2. Click **Braid Drop** at the top. Choose the Channel or container and click **Allow local drops here**. Use **Pop out** to keep a compact window beside Finder.
3. Drag in files or click the drop zone. Each saved copy has a local receipt, byte count and SHA-256 digest. Open **All files** to see older or unavailable destinations. Refresh after changing Channels or containers in another window.
4. Use **Save copy** to retrieve a file. For short UTF-8 TXT, Markdown, CSV or JSON files, **Make capsule** copies the text into local memory with chat inclusion off. **Draft note** prepares a Channel note for review. Inspect the text and recipients in Notes before sending. Receiver outcomes appear on the note.

Drop accepts nonempty files up to 8 MiB each, with 256 MiB or 1,000 files per profile. Matching names and bytes in the same destination are deduplicated. Changed files are stored separately. Capsule title and content share a 6,000-byte budget. Standard note validation also applies.

Files are local database copies associated with Channel and container IDs. They do not sync automatically, go into a prompt, or travel inside a memory export. Container deletion leaves the files available through All files. Revocation stops new drops. Removal does not erase separate notes, capsules or the original file. The database has no additional file encryption or secure erase. Treat unfamiliar downloads as untrusted.

Closing the browser does not quit Braid. Use **Settings & tools → Quit**. Fresh profiles have receiving paused and no MCP clients or rig grants. No account or subscription is needed for local use.

### Windows and Linux

Native installers must be built and tested on their target operating systems.
Use the included target-build instructions and consult the delivery manifest
for actual completed artifacts. Python launcher archives are not native installers.

### Bring your model

Choose an existing Ollama installation or local/LAN OpenAI-compatible server, such as vLLM or LM Studio. Model weights and the inference server are configured separately. Shared-note indexing and semantic retrieval currently require an Ollama embedding model and server, even when completion uses LM Studio or vLLM. Folio editing, memory organization, and export do not require a model.

### Mission memory, organized

Open **Memory** in a Channel. Create named containers, search capsules, and inspect the exact context budget. Each capsule holds a mission, decisions, constraints, and next steps. Select individual capsules deliberately; Channel permission and **Include Channel context** still apply. Edits and moves clear the changed capsule's inclusion. Removing a container keeps its capsules unfiled.

Export one capsule as `.braidmemory`, or a whole container as `.braidcontainer`. Review the import before confirming. Imported text gets new local identities and starts excluded from chat. These readable files do not grant permissions or automatically share, sync, or publish anything. See **MEMORY_CONTAINERS.md**.

Ordinary chat retains up to 24 completed prior turns within a 12,000 UTF-8-byte history budget, not a measured model token window. Verified additive capsule inclusion retains compatible history; edits, removals, permission changes and untracked selection revisions still create a boundary. Exact context and omissions remain reviewable. Chat drafts survive Channel switches while the page stays open. The memory editor checks before discarding changed fields. The existing chat interface and streaming text effect remain available.

### Human-directed agent connections

In **Connections → MCP clients & permissions**, authorize selected tools, Channels, rigs, and exact context excerpts. Clients propose; you review and decide. They cannot approve themselves, execute remotely, send, publish, or browse arbitrary files through Braid's MCP API. Acknowledging uncertain delivery does not retry it.

See **MCP.md**, **PLATFORMS.md**, **SECURITY.md**, and **TEST_RESULTS.md** for setup and measured boundaries. Named external MCP clients are not qualified by this release.

### Recover capsule history

Open **Memory → History & restore** to inspect exact prior revisions. **Move to Trash** keeps a recoverable local copy. Restore creates a new revision with chat inclusion off. An upgrade preserves the current surviving version; older versions already overwritten by earlier builds cannot be reconstructed. See **RECOVERABLE_MEMORY.md**.


### Privacy and network use

The app uses the configured inference endpoint for prompts, and the configured Ollama endpoint for embeddings and shared-note retrieval. An endpoint may be local, LAN or remote; inspect it before transmitting sensitive material. Optional rig connections, transfers, relay and Folio Connect use their configured network services. Folio exports with Connect enabled send a view-count request containing publication and edition IDs to the configured rendezvous server when opened; the published page discloses this. Local profile data and private signing keys are protected by OS permissions, not application-level encryption or a keychain. Use a trusted OS account, disk encryption and protected backups. Do not share unredacted receipts or profiles.

MIT License · Intersignal LLC · [intersignal.org](https://intersignal.org)
