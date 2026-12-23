# Petit Lapin CF-KYA offline pilot

Synthetic application integration only. Approval is a fixture decision about exact draft content. It establishes neither semantic truth nor real-world permission. All application findings report `authorized=false`.

## Verification status

Verified on Windows Python 3.13.14, pydantic-ai-slim 2.84.0 and pydantic 2.14.4. The initial candidate passed 17 tests after correcting the SDK constructor and Windows asyncio test setup. The independently reviewed revision passed all 26 unittest methods in 1.271 seconds, including native approval/override and local concurrent/rollback tests. No attempts were detected by the in-process network tripwires. The positive fixture includes empty stale and counterevidence ID lists; the guard holds if required fields are absent. No external adoption is demonstrated.

## Windows PowerShell from repository root

From this branch, the three files are in `experiments/pydantic-approval-binding/`. Create a fresh virtual environment and install the pinned packages; do not modify existing application environments.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: pydantic-ai-slim==2.84.0 pydantic==2.14.4
$env:PYTHONPATH = 'src'
$env:PYDANTIC_AI_NO_VERSION_CHECK = '1'
$env:PYDANTIC_AI_NO_BANNER = '1'
$env:OTEL_SDK_DISABLED = 'true'
$env:LOGFIRE_SEND_TO_LOGFIRE = 'false'
.\.venv\Scripts\python.exe -m unittest discover -s experiments/pydantic-approval-binding -p test_approval_binding.py -v
```

The test module sets these environment variables before SDK imports. Each test allocates the Windows asyncio loop before patching common DNS and socket paths, disables provider requests, and uses FunctionModel and temporary SQLite storage. These checks are partial network tripwires, not OS-level isolation. No provider credentials or new privileges are required. Package installation requires ordinary package access; the tests themselves run offline.

## Review findings and changes

- The original mutable pending arguments could change between presentation and recording. `prepare_review` freezes the validated draft and canonical state into an immutable string. The fixture reviewer inspects that snapshot. `record_review` rechecks the same snapshot before insertion. Changed content requires a fresh review.
- Trusted declaration changes advance a ledger revision, including changes subsequently reversed in separate transactions. Clock-only advances preserve the binding and trigger fresh expiry and evidence checks. The fixture rejects clock rollback.
- Positive core reports must match the declared verdicts, basis, false authorization flags, grant ID, empty authority reasons and expected evidence structure. Missing or malformed required outputs hold. This is a fixture-specific contract check, not complete validation of every possible core finding.
- The original duplicate-effect branch could commit consumption without inserting an effect. Existing rows are now checked before consumption. Both writes must affect one row. SQL failures escape the transaction and roll back.
- Replays recheck current declarations, time and binding before returning a structurally checked stored result. Missing or malformed results hold. Unexpected database or core exceptions may propagate without producing a new effect.
- Native-only comparison uses a separately configured tool that returns `NATIVE_DRAFT` without writing the guarded ledger. Actual SDK approval, rejection and `ToolApproved(override_args=...)` are exercised through deferred resumption. The guarded ledger has no caller-selectable bypass flag.

## Trust boundary

The host controls identity, session, original pause and history, immutable review presentation, decision recording, configuration, SQLite access, declarations and logical time. `Review` is a Python value, not a signed capability. Callers with arbitrary Python or database access can fabricate or alter fixture state. The fixed call ID is unique only within each isolated fixture. Use fresh databases for this revision.

The declared grant has `requires_approval=false`. Application review is separate from core authority evaluation. The guard refuses grants requiring additional approval. Native approval alone does not satisfy the application binding.

## Transaction scope

`BEGIN IMMEDIATE` serializes writers to the same local database. Current checks, exact comparison, conditional review consumption and unique effect insertion share one transaction. A concurrent direct-ledger test submits four identical attempts through separate connections. A SQLite `BEFORE INSERT` trigger raises `ABORT` after consumption to verify rollback and subsequent retry. This simulates a statement failure, not a power loss or process crash.

The committed SQLite row is the entire synthetic effect. Reopening the file demonstrates local result recovery only. No external delivery, distributed exactly-once guarantee, authenticated identity, tamper-resistant audit trail or production authorization is established.

SDK reference supplied for comparison: [Pydantic AI deferred tools and human approval](https://github.com/pydantic/pydantic-ai/blob/main/docs/deferred-tools.md). The main-branch documentation may differ from the pinned release.

