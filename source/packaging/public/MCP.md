# Optional MCP interoperability

Run Braid first. Open **Connections → MCP clients & permissions**, choose scopes and create a client credential. It is displayed once. The panel shows the exact `BRAID_MCP_URL` for the running Braid app.

On Mac, configure your MCP client to launch the bundled command:

```text
command: /Applications/Braid 2.6 Preview.app/Contents/MacOS/braid-client
arguments: mcp
environment:
  BRAID_MCP_URL: http://127.0.0.1:<Braid-port>
  BRAID_MCP_TOKEN: <the-one-time-credential>
```

This command requires no separate Python installation. On a Python source installation, the equivalent is `python -m braid_client.mcp_server`. The process uses stdio; the private loopback bridge is not a public HTTP MCP endpoint. Keep credentials in your client's secret/environment mechanism, never URLs, screenshots, shared files or command arguments.

The five closed tools are `discover_authorized`, `read_permitted_context`, `propose_note`, `propose_handoff`, and `request_status`. Client labels are human-assigned, not attested application/model identity. External output remains untrusted. Revocation denies subsequent calls; human review and separate send/publish controls remain in force.

The tested adapter implements a tools subset of MCP 2026-07-28 and 2025-11-25. Formal conformance and named-client compatibility are not claimed. No external client configuration is automatically changed by this download.
