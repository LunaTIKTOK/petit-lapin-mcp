"""Exercise the actual stdio process with the official MCP client's public API."""

import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    async with stdio_client(
        StdioServerParameters(
            command=sys.executable, args=["-m", "petit_lapin_mcp.server"]
        )
    ) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            init = await session.initialize()
            assert init.serverInfo.name == "Petit Lapin"
            tools = (await session.list_tools()).tools
            assert {t.name for t in tools} == {"challenge_decision", "check_authority"}
            for tool in tools:
                annotations = tool.annotations
                assert annotations.readOnlyHint is True
                assert annotations.destructiveHint is False
                assert annotations.idempotentHint is True
                assert annotations.openWorldHint is False

            async def call(name, request, want_error=False):
                res = await session.call_tool(name, {"request": request})
                assert bool(res.isError) == want_error, res
                if want_error:
                    return
                assert res.structuredContent["authorized"] is False, res
                assert res.structuredContent["basis"] == "caller_declarations_only", res
                return res.structuredContent

            c = {
                "id": "refund",
                "assertion": "Refund is outstanding",
                "falsifier": "Completed refund record",
            }
            e = {
                "id": "record",
                "claim_id": "refund",
                "stance": "supports",
                "source_ref": "fixture 01",
                "observed_at": 99,
            }
            req = {
                "claims": [c],
                "evidence": [e],
                "as_of": 100,
                "max_evidence_age_s": 10,
            }
            assert (await call("challenge_decision", req))[
                "verdict"
            ] == "NO_DECLARED_CRITICAL_GAP"
            for age in (0, 10, 11):
                result = await call(
                    "challenge_decision",
                    req | {"evidence": [e | {"observed_at": req["as_of"] - age}]},
                )
                fresh = age <= req["max_evidence_age_s"]
                expected_verdict = "NO_DECLARED_CRITICAL_GAP" if fresh else "HOLD"
                expected_stale = [] if fresh else ["record"]
                assert result["verdict"] == expected_verdict
                assert result["findings"][0]["stale_evidence_ids"] == expected_stale
            req["evidence"].append(
                e | {"id": "contra", "stance": "contradicts", "observed_at": 20}
            )
            held = await call("challenge_decision", req)
            assert held["verdict"] == "HOLD"
            assert held["findings"][0]["counterevidence_ids"] == ["contra"]
            assert held["findings"][0]["stale_evidence_ids"] == ["contra"]
            assert (
                await call(
                    "challenge_decision", req | {"evidence": [e | {"observed_at": 101}]}
                )
            )["verdict"] == "HOLD"
            assert (await call("challenge_decision", req | {"evidence": []}))[
                "verdict"
            ] == "HOLD"
            assert (
                await call(
                    "challenge_decision", req | {"claims": [c | {"critical": False}]}
                )
            )["verdict"] == "HOLD"
            for bad in (
                req | {"claims": [c] * 33},
                req | {"claims": [c, c]},
                req | {"evidence": [e | {"claim_id": "unknown"}]},
                req | {"evidence": [e | {"source_ref": "y" * 1001}]},
                req | {"evidence": [e, e]},
                req | {"as_of": "100"},
            ):
                await call("challenge_decision", bad, True)

            scope = {
                "principal": "shop",
                "agent": "agent-1",
                "action": "refund",
                "resource": "order-1",
            }
            grant = scope | {
                "grant_id": "grant-1",
                "valid_from": 90,
                "expires_at": 110,
                "revoked": False,
                "policy_version": "v1",
                "requires_approval": False,
            }
            auth = {
                "requested": scope,
                "grant": grant,
                "as_of": 100,
                "expected_policy_version": "v1",
            }
            assert (await call("check_authority", auth))[
                "verdict"
            ] == "DECLARED_SCOPE_MATCH"
            for at in (90, 109):
                assert (await call("check_authority", auth | {"as_of": at}))[
                    "verdict"
                ] == "DECLARED_SCOPE_MATCH"
            for field in scope:
                changed = auth | {"requested": scope | {field: "other"}}
                assert (await call("check_authority", changed))["reasons"] == [
                    field.upper() + "_MISMATCH"
                ]
            for at in (89, 110):
                assert (await call("check_authority", auth | {"as_of": at}))[
                    "reasons"
                ] == ["OUTSIDE_DECLARED_VALIDITY"]
            for field, reason in (
                ("revoked", "DECLARED_REVOKED"),
                ("requires_approval", "APPROVAL_NOT_VERIFIED"),
            ):
                assert (
                    await call(
                        "check_authority", auth | {"grant": grant | {field: True}}
                    )
                )["reasons"] == [reason]
            assert (
                await call("check_authority", auth | {"expected_policy_version": "v2"})
            )["reasons"] == ["POLICY_VERSION_MISMATCH"]
            await call(
                "check_authority", auth | {"grant": grant | {"expires_at": 90}}, True
            )
            await call(
                "check_authority", auth | {"grant": grant | {"bogus": True}}, True
            )
            print("PASS: MCP initialize, discovery and 28 tool calls")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=30))
