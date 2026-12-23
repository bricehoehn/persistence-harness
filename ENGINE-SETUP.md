Connect a local model server
============================

The default setting, inference = "managed", keeps the existing launcher. To use another engine, start its local OpenAI-compatible server yourself. Keep it running while the harness uses it. The harness will send it private run data, so use a server you trust and check where it forwards requests.

Set the model, context size, quantization, reasoning mode and chat template in the server. It must support GET /v1/models and streaming POST /v1/chat/completions with tool calls, call indices, a tool_calls finish reason and tool replies. Verify that its template safely handles control tokens in untrusted text. A plain text completion API alone is insufficient.

In the application, setup does this for you: "It already runs" for a server you start yourself, and "Start my own engine program" for a program that is started and ended with each run (harness/own_engine.py). It tests what the engine can do and keeps the result in the data folder under storage/engines, one file for each engine, never changed. A run names that file with engine_file and engine_sha256. The steps below are for a run made by hand.

Check the connection
--------------------

Run these commands from the repository root with the project's Python environment. Replace the port with yours. The harness accepts local HTTP on 127.0.0.1, localhost or [::1] with an explicit port. For bearer authentication, set HARNESS_MODEL_API_KEY in the environment of both the check and the harness. Keep keys out of files and URLs.

    python -m harness.endpoint --url http://127.0.0.1:1234/v1

Use an exact model ID from that list. Replace 65536 with the window actually loaded by the server. Omit --context only when the selected entry reports loaded_context_length. A training maximum alone is insufficient. Use --max-output-tokens for an explicit lower reply cap. The profile generator requires at least 32768 tokens.

    python -m harness.endpoint --url http://127.0.0.1:1234/v1 --model "local/example" --context 65536 --probe

The probe sends a synthetic request for a single tool call. It executes nothing and sends no run history. If the check fails, verify the model ID, tool support and chat template before starting a run.

Apply the profile
-----------------

Copy the printed settings into the top level of a fresh run's life.toml before any table headers. Replace duplicate keys. Leave managed server paths commented and omit strata_config. Use --vision only if the server and model accept images. The probe checks text and tool calls only. Test images separately before relying on screenshots.

The external server owns model loading and unloading. Stopping the harness or using the PC switch disconnects requests. The server may keep computing and holding GPU memory. This mode uses reported usage and estimates where exact counts are unavailable. It can check a reported loaded window but cannot verify the rendered template, restore managed cache slots or enforce engine-specific reasoning controls. VM and embedding setup are separate.
