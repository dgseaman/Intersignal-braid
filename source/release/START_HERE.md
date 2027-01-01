# Start Braid Archangel 1.9.5

Quit the previous Braid version before using an existing profile. Back up the profile.

- **Mac (Apple silicon, macOS 13+):** extract the ZIP, copy Braid.app to Applications,
  and open it. Runtime included. The app is ad-hoc signed, not notarized; macOS may
  require opening approval through Privacy & Security.
- **Windows:** extract everything and double-click Start Braid.cmd. Standard
  CPython 3.10–3.13 with pip/venv is required. Keep the whole folder together.
- **Linux:** extract everything and run `sh "Start Braid.sh"` from that folder.
  Standard CPython 3.10–3.13 with pip/venv is required.

Windows/Linux first setup installs pinned dependencies into a private runtime.
See docs/OFFLINE.md to prepare an offline pack.

## Start a conversation

Choose **Chat with Local AI**. Open or create a Channel and select a completion
model. Ollama's installed local models continue to be discovered automatically.
For vLLM, LM Studio, or a compatible server, configure the server address and port
in the inference controls and discover its models. A server that does not require
authentication needs no API key. Choose its model and send your first message.
You can use an existing server without changing its deployment.

For Mariana's vLLM deployment, use Mariana's reachable hostname or LAN IP with port
8888. Select `deepseek-v4-flash-0731` if that is the exact ID returned by the server.
`intersignal.local` may point to the separate web interface; use the address that
actually serves `/v1/models` and `/v1/chat/completions`. Braid and the independent
interface can use the same inference server concurrently, subject to server capacity.

A Channel works for a private AI conversation before you connect another rig.
Shared notes remain optional and follow the Channel's current permissions.
Choose connected rigs and exchange/approve public rig cards when ready for peer
communication. Handoff receipts retain their separate sent/received/accepted/indexed
states. Existing Ollama embedding and semantic transfer setup remains available.

For publishing, choose **Try a sample conversation** or open Folio. Review and
approve the exact public edition before exporting. Samples need no model or peer.
Nothing is automatically published from an ordinary chat.

Read RELEASE_NOTES.md, MIGRATION_NOTES.md, TEST_RESULTS.md, and UAT.md before testing.
