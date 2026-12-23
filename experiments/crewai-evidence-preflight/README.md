# CrewAI evidence preflight

A small offline integration of the public Petit Lapin MCP / CF-KYA checks with CrewAI's before-tool hook. The only operation records a synthetic record identifier and SHA-256 digest in a Python list.

## Target environment

- CrewAI 1.15.54
- Pydantic 2.14.4
- Python 3.11 or later, with pytest installed
- Public core at `src/petit_lapin_mcp/core.py`

[Official CrewAI tool hooks documentation, v1.15.52](https://docs.crewai.com/v1.15.52/en/learn/tool-hooks)

The documentation link refers to the requested nearby documentation release. The version test checks the exact installed runtime versions.

## Run

From the public repository root with the existing virtual environment activated, run in PowerShell:

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
$env:OTEL_SDK_DISABLED = 'true'
$env:CREWAI_DISABLE_TELEMETRY = 'true'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:TERM = 'dumb'
$env:CI = 'true'
Remove-Item Env:FORCE_COLOR -ErrorAction SilentlyContinue
cmd.exe /d /c "python -B -X utf8 experiments/crewai-evidence-preflight/run_pytest_plain.py -q -p no:cacheprovider experiments/crewai-evidence-preflight/test_preflight.py <NUL >crewai-preflight.log 2>&1"
$pytestExit = $LASTEXITCODE
Get-Content -LiteralPath .\crewai-preflight.log -Encoding UTF8
if ($pytestExit -ne 0) { throw "pytest exited with code $pytestExit" }
```

The test-only plain-console wrapper prevents Rich from using Windows native terminal rendering; it does not change CrewAI tool execution or suppress exceptions. Inspect the complete log for background event-handler exceptions even when pytest exits successfully.

On POSIX shells:

```sh
PYTHONPATH="$PWD/src" OTEL_SDK_DISABLED=true CREWAI_DISABLE_TELEMETRY=true python -m pytest -q experiments/crewai-evidence-preflight/test_preflight.py
```

No account, model endpoint, API key, MCP server process, or developer credentials are required. A scripted `BaseLLM` supplies a native function call followed by a final response. Tests invoke `Agent.kickoff` and inspect actual tool call records. They guard Python socket connect and connect_ex against external destinations during imports and tests. This guard is best effort and does not provide OS-level network isolation.

## Decision boundary

The trusted application registers a zero-argument supplier that returns current evidence, a declared grant and requested scope, and a separately assigned fixture approval. For every matching tool invocation, the hook calls the supplier once and deep-copies its returned inputs before checking them. Changes such as revocation after registration are therefore visible at the next invocation when reflected by the supplier. The agent can submit only `record` and `digest`. The strict tool schema rejects additional arguments, including `approval`, `evidence`, and `grant`. The supplier is application-owned and is never a tool argument. The expected record is `fixture-record-001`, and the expected digest is SHA-256 of the UTF-8 bytes of `fixture-record-001:synthetic draft`.

The integration imports `challenge_decision(EvidenceRequest)` and `check_authority(AuthorityRequest)` directly from `petit_lapin_mcp.core`. It additionally holds on any reported stale evidence, including stale evidence alongside fresh support, and any reported finding reasons. The application compares the requested scope with its independently assigned fixture scope. Fixture approval cannot override a core hold.

| State | Effect | authorized |
| --- | --- | --- |
| `HOLD` | Explicitly return `False` before the named draft call | `false` |
| `DRAFT_ONLY` | Permit the synthetic in-memory draft call | `false` |

Neither state establishes truth, identity, permission, or real-world authority. Evidence and grants remain synthetic declarations supplied by the application. The fixed fixture clock makes freshness tests reproducible and does not establish live freshness. Per-invocation copying provides no production attestation, atomic read, or time-of-check/time-of-use guarantee. A change after the supplier read can still occur before execution. Without the hook, the harmless draft tool executes even when evidence is absent.

## Scope and limitations

CrewAI hook registration is process-wide. This experiment filters by a dedicated tool name, leaves unrelated names alone, and unregisters only its own callback in `finally`. Run it sequentially in an isolated process with a unique tool name. Concurrent agents sharing that name are outside its scope. The declared agent identifier is fixture data, with no runtime identity attestation.

Supplier, copying, validation, and verifier exceptions inside the callback produce an explicit hold because framework hook exceptions may be swallowed. Registration failures, skipped hook paths, other hooks, direct tool invocation, framework changes, and failures outside the callback remain outside this demonstration. There is no global deny-all policy or modification of CrewAI defaults or installed files. Do not use this as production enforcement or connect it to real systems, funds, or consequential actions.

## Verification status

Initial actual run against CrewAI 1.15.54 using `Agent.kickoff` reported **23 passed**. Background Rich event handlers also emitted Windows terminal console exceptions. The pytest pass count alone does not establish a clean run.

Final run on Windows / Python 3.13, with CrewAI 1.15.54 and Pydantic 2.14.4: **29 passed, 213 dependency deprecation warnings, 10.98 seconds**, exit 0. The plain-console runner produced no fatal terminal exceptions or handler errors. The revised tests include fresh evidence, exact draft approval, explicit hold on current revocation or missing evidence after hook registration, supplier and verifier errors, and a comparison without the hook. This is a synthetic integration result, not a live security assessment or an upstream CrewAI patch.
