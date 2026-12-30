# Diagnose a recorded agent run (experimental)

**Who this is for:** engineers who already have a runnable, tool-using agent and
an OpenTelemetry GenAI or OpenInference trace export. If an agent fails a task, this gives a local
first look at where the recorded operation failed or repeated and whether
resource telemetry is present. It is not a scanner of arbitrary chat windows
or an installation inventory.

## Start with your own trace

Export a relevant execution from your existing instrumentation as **OTLP
JSON or OTLP JSON Lines** with the standard `resourceSpans / scopeSpans / spans` structure.
Use a redacted test trace, not live customer data. A proprietary trace export
or arbitrary log format is not supported. The source must be a regular local
file (at most 8 MiB / 10,000 spans).

From the repository or extracted [offline ZIP](https://agentprecheck.syedtashfin.com/assets/agentprecheck/offline-checker.zip),
with Python 3.12+ and **no dependencies or provider keys**, run:

```bash
python3.12 scripts/inspect_trace.py --trace agent-trace.json --out-dir diagnostic
```

For native OTLP JSON Lines (one trace payload per line), run:

```bash
python3.12 scripts/inspect_trace.py --format jsonl --trace agent-trace.jsonl --out-dir diagnostic-jsonl
```

Open `diagnostic/report.html` (or `diagnostic-jsonl/report.html`) locally. The directory must be new; nothing is
overwritten. The JSON report is in the same directory. No model calls, network
requests or agent changes occur. Exit 0 means the trace was parsed and
diagnosed, **not** that the agent passed. Exit 2 means blocked or invalid input.
A blocked report may still be written to explain missing evidence.

The report prioritizes reported errors and repeated tool-call patterns with
local evidence ordinals (1-based position in flattened resource/scope/span
order). Look up an ordinal in the HTML tables or under `evidence_locations`
in the JSON report. For example, `4 (ERROR) · trace-002 · batch 2, line 3,
resource 2, scope 2, span 2` points to the second span in the second scope
of the second resource on line 3. Positions start at 1. Blank lines count
toward JSONL line numbers but do not count as batches. A single JSON document
has batch 1 and a null line. Trace aliases follow first appearance in the
export. Tool rows list ordinals with a reported error in `evidence_error_ordinals`.
If a tool reports an error without a usable name, look up its ordinal under
`tool_calls.unknown_name_error_ordinals`. It has a location in the report
without an invented tool alias.

These fields extend the v1 report. Update older strict renderers alongside
the parser so they accept the new fields. The updated renderer also reads
earlier v1 reports that contain only ordinals.

Inspect the span locally and keep the raw trace private. The report omits tool
names and arguments. Compare aliases only within the same export. Investigate
repeated calls before drawing conclusions about waste or loops. A reported OK
status does not establish correct task completion. Status UNSET is unknown.

Only explicit GenAI CLIENT model spans contribute to the recorded model
totals; aggregate/non-client wrappers are excluded. Nested client spans
are ambiguous and totals are withheld. Missing, invalid or ambiguous values
are unknown. Span-duration sums are not end-to-end wall-clock latency.
Token counts come from instrumentation and may be estimates; monetary cost
and total agent usage are not inferred.

## OpenInference spans

The same OTLP commands accept explicit [OpenInference span kinds](https://github.com/Arize-ai/openinference/blob/main/spec/general/span-kinds.md).
`openinference.span.kind` must be `TOOL` or `AGENT` to contribute to the
tool or agent counts. Both use the recorded OTLP status. Tool grouping uses
`tool.name` and repeat detection can use `tool.id`. Neither `input.value`
nor [`tool.parameters`](https://github.com/Arize-ai/openinference/blob/main/spec/attributes/semantic-conventions.md#tool)
is used as a call argument. OpenInference token totals are not inferred.

When both attributes are present, the diagnostic counts each span once under
its GenAI operation. It accepts the pairs emitted by
[OpenInference Python 0.1.51](https://github.com/Arize-ai/openinference/blob/python-openinference-instrumentation-v0.1.51/python/openinference-instrumentation/src/openinference/instrumentation/_genai_conversion.py#L242-L256).

| `openinference.span.kind` | `gen_ai.operation.name` |
| --- | --- |
| `AGENT` | `invoke_agent` |
| `TOOL` | `execute_tool` |
| `LLM` | `chat` or `text_completion` |
| `EMBEDDING` | `embeddings` |
| `RETRIEVER` | `retrieval` |

Other pairs and conflicting tool names or call IDs block the diagnostic.
For example, GenAI `create_agent` and `invoke_workflow` remain supported on
their own, but pairing either with `AGENT` is ambiguous. Unsupported
OpenInference kinds without a GenAI operation are excluded with a warning
when supported spans are present. The warning flags reported errors among
the excluded spans. An export with no supported spans is blocked.

## What remains untested

Declared capabilities, task completion, actual permission decisions and safety
require independent observations and reviewed rules. This route does not
test the agent, replay side effects, discover every tool, certify a release,
or automatically compare unlike traces. For a reviewed release decision,
use the existing [workflow checker](workflow-contract.md) and an optional
pinned passing result for the same evaluation profile. An isolated live test
may consume the candidate's existing model budget, unlike this diagnostic.

## Optional example and reproducibility

Two [recorded traces](../examples/trace-diagnostics/) came from actual Pydantic
AI SDK execution with its local scripted FunctionModel and OpenTelemetry SDK,
using fictional tickets and no external inference. A failed callback, duplicate
read and missing final answer are recorded separately by an independent test
ledger. The diagnostic reports trace error/repetition/usage but appropriately
does not infer actual task success from telemetry alone. FunctionModel token
values are estimates, not billed tokens.

Sources: [OTLP JSON protocol](https://opentelemetry.io/docs/specs/otlp/) and
[GenAI attributes](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/).

## Hermes / NeMo Relay

The [official Hermes NeMo Relay integration](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/integrations/nemo-relay.md) documents GenAI OTLP capture. [NeMo Relay 1.0 file sinks](https://docs.nvidia.com/nemo/relay/v1.0.0/configure-plugins/observability/opentelemetry#trace-file-sinks) support local OTLP JSON Lines. If you already have this export, use the JSONL command above. Standard Hermes session transcript exports are **not** OTLP. Do not enable user-wide capture or share raw prompts; even limited capture can include sensitive content. New capture configuration must be isolated and explicitly approved. This importer was validated against an actual Relay 1.0.0 native exporter using scripted fictional callbacks, not against a live Hermes deployment.
