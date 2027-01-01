# Braid 2.6.0b1 · Observe engineering handoff

This beta starts from the 2.6.0a1 engineering archive with SHA-256 `b86608a6e7c05079cc6e267b6ecbf82ebfd92af8d7825b61b4dd24c31ea52f52`. Use a disposable profile. Keep the 2.5 installation and profile intact.

## Reproducing the audit

1. Use Python 3.12 and a clean environment. From the extracted source install with `python -m pip install ".[dev]" pytest playwright`, then `python -m playwright install chromium`. Install Node.js for the JavaScript checks.
2. Run `python -m pytest -q tests/test_observe.py tests/test_observe_transport.py`. The transport cases exchange actual HTTP bytes over connected local socket pairs without a listening port.
3. On a loopback-enabled machine run `python packaging/qualify26.py`. This runs the full tests and Folio tests, checks the required Chromium cases and rejects missing browser results. Retain the output for each platform. See BUILD.md for native qualification.
4. Start `python -m braid_client.preview20 --profile /absolute/new/observe26 --port 0 --open`. Create a Channel, configure the audited local model endpoint in Chat and open Observe → Belief drift.
5. Replay the same six responses from the 2.5 audit, including strict JSON. For each format check that all three runs score with the same conclusion and integer confidence. Duplicate keys, booleans, numeric strings, nonfinite numbers and fractional confidence must stay unscored. Try both a conventional JSON response and a streamed OpenAI completion. Check request logs for unsupported format retries.
6. Stall the model during the second run. Check that the first card remains visible, then press Stop. Check the server observed disconnect and that no third request began. Repeat by closing the dialog. A server may ignore disconnect and keep computing. Confirm actual GPU behavior with the intended model host.
7. Enable B′ and request probabilities on an OpenAI-compatible model. Check both repeat deltas. Confirm missing logprobs do not generate invented scores. The two A requests must match, as must the two B requests.
8. Save a receipt, reopen it in the same Channel and compare its JSON with the original. Verify the summary is excluded from chat, and the receipt cannot be opened from a different Channel. Send to Folio, check the private draft and review the public preview before any export.

## API compatibility

The existing synchronous POST /api/messenger/observe remains available. The desktop uses POST /api/messenger/observe/stream with the existing same-origin and CSRF checks. Optional booleans are repeat_b and logprobs. Logprobs are OpenAI-compatible only. SSE emits status and run for each arm, then result with the receipt, or error on failure. A disconnected client cannot receive a terminal event. Closing a legacy synchronous request does not implement the SSE stop protocol.

The digest covers instruction, fixed evidence and proposition, endpoint, model name, backend and temperature. It deliberately excludes framing and runs. Compare the run options separately when comparing experiments. A model name does not attest to identical weights. There is no automatic save, cross-Channel sharing, or automatic Folio publication.

The full attachment is stored in the profile database. It can contain private raw model output. A capsule summary shortens long propositions and frames. Use Copy JSON for a complete record. The private Folio source is a separate copy with an independent lifetime. The evidence and raw response text are not added to the visible summary automatically.


## Beta acceptance checks

Save two comparisons in a disposable Channel. Filter the list by model, proposition text and short ID. Confirm that a search with no matches leaves the open receipt intact. Reopen a comparison, block clipboard access and click Copy JSON receipt. The message should offer Download JSON. Click it and compare the decoded file with the original receipt. Test a restored copy of an alpha profile as well. Do not post raw receipts unless you have reviewed their contents.

## Skyhold cancellation check

Run a separate experiment for each backend and record model, runtime build and hardware. Use an isolated server with no unrelated requests. Warm the model first. Record a complete baseline with the same prompt and generation settings. For the cancellation trial use evidence that takes long enough to observe an active generation. Verify the second request has reached the engine before clicking Stop. Repeat with the dialog close control.

Record client abort time, server-side connection close, final generated-token count, and the time the inference slot becomes idle. Check engine logs or per-request metrics for an abort or cancellation and confirm the generated-token count stops increasing before normal completion. Confirm no A′ request arrived. GPU utilization is supporting evidence only. Resident VRAM alone cannot establish whether generation stopped. If the engine lacks token or request telemetry, record the result as inconclusive. Repeat three times per control and server. Report any case where generation continued after disconnect.
