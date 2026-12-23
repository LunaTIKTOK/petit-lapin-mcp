# Experimental CF-KYA preflight for LangChain

SPDX-License-Identifier: MIT

This offline experiment asks whether a human-approved synthetic draft should still run when its declared evidence or delegation changes during an interruption.

Native [`HumanInTheLoopMiddleware`](https://docs.langchain.com/oss/python/langchain/middleware/overview) handles the review decision. The application adds a separate check at tool dispatch using its own declarations. The only tool records a fixed synthetic draft in memory.

## Verification status

The initial suite passed all **8 unittest methods**, including their subtests, in **1.152 seconds** on Windows Python 3.13 with the pinned runtime. That run used socket denial and exercised native LangChain HITL interruption and LangGraph checkpoint resume.

The independently reviewed final suite passed **9 unittest methods and 65 subtests** in **2.764 seconds** on the same pinned Windows runtime. It includes a distinct test for inconsistent positive verifier results and extended subtests. Both the native-approval-only comparison and the guarded draft path were executed. No external network attempts were detected by the in-process checks. This is an offline developer experiment, not production evidence.

## Runtime and installation

The experiment targets Windows Python 3.13 with these pinned dependencies.

| Distribution | Version |
| --- | --- |
| `langchain` | `1.7.1` |
| `langchain-core` | `1.9.6` |
| `langgraph` | `1.3.6` |
| `pydantic` | `2.14.4` |

The repository must contain the existing `src/petit_lapin_mcp/core.py`. The pilot uses that implementation directly and makes no changes to it.

Place `preflight.py` and `test_preflight.py` under `experiments/langchain-evidence-preflight/`. From the repository root, activate the intended Windows Python 3.13 environment.

Install the pinned dependencies if they are not already installed.

```powershell
python -m pip install langchain==1.7.1 langchain-core==1.9.6 langgraph==1.3.6 pydantic==2.14.4
```

Package installation may require access to a package index. The experiment itself requires no provider keys, provider requests or pytest installation.

Run the suite in PowerShell.

```powershell
$env:PYTHONPATH = 'src'
python -m unittest discover -s experiments/langchain-evidence-preflight -p 'test_*.py' -v
```

The suite checks Windows, the Python major and minor version, and all four distribution versions. Other platforms and dependency combinations are outside the tested scope.

## Expected experiment

| Native review | Dispatch check | Change while paused | Expected draft calls |
| --- | --- | --- | ---: |
| Approve | Absent | Grant revoked | 1 |
| Approve | Absent | Evidence removed | 1 |
| Approve | Present | None | 1 |
| Approve | Present | Grant revoked | 0 |
| Approve | Present | Evidence removed | 0 |
| Approve | Present | Evidence becomes contradictory | 0 |
| Approve | Present | Declared time advances beyond evidence age limit | 0 |
| Reject | Present | None | 0 |

The count comes from appending validated arguments inside the decorated tool body. The test records middleware findings independently. An approval, a positive preflight finding or a scripted assistant response cannot establish that the append occurred.

## Execution path

`create_agent` uses a scripted `FakeMessagesListChatModel` subclass whose `bind_tools` returns itself. An `AIMessage` requests the fixture tool and a subsequent scripted message finishes the conversation. Each agent owns its `InMemorySaver`, supplier, findings and draft list.

Native HITL collects reviewable calls in its `after_model` phase and interrupts with a batch of action requests. The fixture supplies one call per batch. The test resumes the saved thread using `Command(resume={'decisions': [{'type': 'approve'}]})` or a native rejection decision. The test supplies these decisions programmatically. No human identity or approval provenance is established.

Native rejection prevents dispatch. The rejected call produces no supplier read, adapter finding or draft append. Its native tool response remains associated with the original call ID.

For an approved fixture call, `@wrap_tool_call` reads the trusted application supplier exactly once at dispatch and copies that snapshot. It revalidates the nested declarations and evaluates both existing core functions against the same copied input. There is no pre-interrupt evidence cache and no second supplier read within that dispatch.

A failed check records `HOLD` and returns an error `ToolMessage` with the original `tool_call_id`. A successful check records `PREFLIGHT_PASS` immediately before invoking the SDK handler. Every finding carries `authorized=false`.

The handler runs outside the verifier exception boundary. A handler failure can therefore follow a positive check. `PREFLIGHT_PASS` means only that the fixture checks passed. It conveys neither permission nor a completed effect.

## What is checked

- Strict draft arguments permit only `record` and `digest`. Model-supplied evidence, grants, approval flags and timestamps are rejected.
- The draft must equal both the application snapshot's expected draft and the fixed synthetic record and digest. The tool body also refuses other drafts when the comparison agent omits the preflight.
- The requested principal, agent, action, resource and expected policy must match the fixture.
- Evidence and authority declarations must share one `as_of` timestamp. The fixture fixes the critical claim, assertion, falsifier and maximum evidence age.
- The existing core must return `NO_DECLARED_CRITICAL_GAP` and `DECLARED_SCOPE_MATCH`, with `authorized` exactly `false` and `basis` equal to `caller_declarations_only`.
- A positive result must match the expected core result structure, including the grant ID, claim ID, support IDs and empty reason and anomaly lists. Unexpected additional fields on positive results cause a hold. This deliberately couples the pilot to the supplied core contract.
- Missing, stale, future or contradictory evidence holds the call. The fixture also holds mixed fresh and stale support, even when the core reports sufficient fresh support.
- Revocation, invalid grant timing, policy mismatch, unresolved approval requirements, invalid declarations, unexpected verifier results and supplier or verifier exceptions hold the call.

The synthetic grant declares `requires_approval=False`. Native HITL independently requires review for this tool. A grant declaring `requires_approval=True` still produces the core's `APPROVAL_NOT_VERIFIED` hold. The adapter never rewrites that grant or treats an SDK review decision as verified authority.

## Review findings and coverage

The original native execution path already separated review from dispatch and read the supplier once per approved fixture dispatch. Its rejection test checked the absence of dispatch, and its evidence tests covered removal, stale support, future timestamps and contradictions during an interruption.

The review identified three concrete boundaries worth making explicit.

1. The original `DRAFT_ONLY` finding was recorded before the SDK handler ran. The revised name `PREFLIGHT_PASS` describes the event that actually occurred.
2. The original positive-result checks inspected selected fields and accepted additional fields. The revised checks require the current positive result shapes. Fault-injection tests cover inconsistent findings, incorrect grant IDs, unexpected fields, malformed collections and numeric values substituted for boolean flags.
3. The original decorated tool accepted arbitrary string-valued records and digests when invoked without the guard. The tool now enforces the fixed fixture values independently, including in the native-only comparison.

Additional subtests advance the shared declared timestamp while leaving the observation unchanged, mutate a previously validated evidence list into an invalid duplicate-ID state, and replace the application snapshot between successive approved dispatches. The rejection test also checks the supplied native rejection feedback.

The tests use the real decorated tool and native agent dispatch. Fault-injection cases temporarily replace individual verifier functions. The ordinary cases use the existing core directly. Independent agents use separate checkpointers even when their configured thread IDs are identical.

## Offline boundary

Tracing and telemetry environment switches are set before framework imports. These switches affect the Python process, so run the pilot in its own test process.

The harness denies selected Python socket connection, DNS lookup and datagram-send operations during framework imports and integration test execution. It records attempts so an internally caught socket exception still fails the test context. These checks provide an in-process safeguard with limited coverage. They do not establish operating-system network isolation.

The scripted model makes no provider requests. The fixture registers exactly one synthetic tool.

## Limits

The application is trusted to supply the snapshot. The model supplies only draft arguments. The adapter checks declarations against a fixed fixture and relies on the supplied core for their evaluation. It does not authenticate a grant, verify a source, establish semantic truth, prove completeness or consult an independent clock.

Evidence freshness is relative to the declared `as_of` value. An unchanged old snapshot can still pass if its declarations remain internally consistent. A replacement snapshot with different valid supporting evidence can also pass. The pilot evaluates the dispatch-time snapshot and does not establish that a reviewer saw or approved those exact declarations.

Copying the snapshot does not guarantee an atomic supplier read or prevent changes between verification and execution. The middleware does not provide transaction isolation, exactly-once execution or protection against replay.

Native review is configured separately in the fixture agent. The preflight middleware does not independently enforce the presence of that middleware or verify an approval receipt. A hold applies to the individual tool call. It does not terminate the agent or prevent a later request.

This experiment covers one synchronous, harmless in-memory draft tool. There is no real account, external write, provider operation or authorization decision. It makes no production security or deployment claim.

## License

MIT, under the repository's MIT license.
