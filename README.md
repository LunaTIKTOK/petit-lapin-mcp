# Petit Lapin MCP

A free local MCP server for preflighting an agent decision. It runs over stdio and its tools do not use a model, open a network connection, write files, or retain requests. No paid account, keys, or tokens.

| Tool | Returns |
|---|---|
| `challenge_decision` | The IDs of support and counterevidence on each claim, missing falsifiers, stale/future timestamps, and whether a critical gap warrants a hold. |
| `check_authority` | A hold or declared scope match after exact agent, principal, action, resource, policy version and validity checks. |

**Not a permission or truth system.** An agent can supply fabricated evidence or grants. A declared match is not authorization, and `authorized` is always false. A real action executor still needs a trusted clock, authenticated identity, independently verified sources and grants, and dispatch-time revocation and approval checks. Both tools take timestamps as Unix seconds. Counterevidence is surfaced even when stale or future-dated so it cannot silently disappear. The server does not vet citations or follow URLs.

## Security research

**[MCP Manifest Lock](https://github.com/LunaTIKTOK/petit-lapin-mcp/tree/manifest-lock-pilot/experiments/manifest-lock)** — An experimental client-side tool-definition drift check. A renamed schema, annotation or deployment identity cannot silently retain a prior review. 16 local tests passed. It is a standalone pilot; it does not grant authority or invoke tools.

## Framework integrations

**[CrewAI evidence preflight](https://github.com/LunaTIKTOK/petit-lapin-mcp/tree/crewai-evidence-preflight-pilot/experiments/crewai-evidence-preflight)** — Actual CrewAI 1.15.54 tool dispatch, application-owned evidence and scope refreshed at each call, synthetic draft-only behavior. 29 offline tests passed. This is advisory integration, not production authorization.

**[LangChain approval-resume evidence preflight](https://github.com/LunaTIKTOK/petit-lapin-mcp/tree/langchain-evidence-preflight-pilot/experiments/langchain-evidence-preflight)** — Actual LangChain 1.7.1 human-review interrupt/resume and tool middleware. Native approval alone does not recheck changed evidence; the synthetic preflight holds revoked or missing declarations. 9 unittest methods and 65 subtests passed offline. No real authorization or execution claim.

**[Pydantic AI exact approval binding](https://github.com/LunaTIKTOK/petit-lapin-mcp/tree/pydantic-approval-binding-pilot/experiments/pydantic-approval-binding)** — Actual Pydantic AI 2.84.0 deferred approval and argument override. A separate synthetic app review binds exact draft and declaration revision; atomic SQLite effect and receipt resist duplicate replays. 26 offline unittest methods passed. Local fixture only, not production authorization or external settlement.

## Get started

From this directory, on Python 3.11 or later:

```sh
python -m venv .venv
.venv/bin/python -m pip install .
```

Point your MCP client at a stdio command like this, substituting the absolute virtual-environment path (`.venv\\Scripts\\python.exe` on Windows):

```json
{
  "mcpServers": {
    "petit-lapin": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["-m", "petit_lapin_mcp.server"]
    }
  }
}
```

Example tool arguments for `challenge_decision`:

```json
{"request": {
  "as_of": 1000,
  "max_evidence_age_s": 300,
  "claims": [{"id": "refund", "assertion": "Order has not been refunded", "falsifier": "A completed refund exists"}],
  "evidence": [{"id":"record","claim_id":"refund","stance":"contradicts","source_ref":"Synthetic order record","observed_at":990}]
}}
```

Expected: `HOLD`. These are structural checks on synthetic inputs, not evidence of real-world accuracy. Run `python tests/smoke_stdio.py` in the installed environment to verify MCP initialize, tool discovery, and tool calls end to end.

This first release includes only the two tools above. It is not the full legacy Philosophy Tools suite or the production CF-KYA gateway.

## License and scope

MIT licensed. This v0.1 ships two advisory tools from Petit Lapin Trading Ltd. There is no hosted endpoint, metering, or payment setup in this repository.
