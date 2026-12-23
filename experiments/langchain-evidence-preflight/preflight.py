"""Experimental CF-KYA preflight for one synthetic LangChain tool.

SPDX-License-Identifier: MIT
"""

import os

os.environ['OTEL_SDK_DISABLED'] = 'true'
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING_V2'] = 'false'
os.environ['LANGGRAPH_CLI_NO_ANALYTICS'] = '1'

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from langchain.agents.middleware import HumanInTheLoopMiddleware, wrap_tool_call
from langchain.tools import tool
from langchain_core.messages import ToolMessage
from pydantic import BaseModel, ConfigDict

from petit_lapin_mcp.core import (
    AuthorityRequest,
    EvidenceRequest,
    Scope,
    challenge_decision,
    check_authority,
)

TOOL_NAME = 'petit_lapin_fixture_draft'
RECORD = 'fixture-record-001'
DIGEST = sha256(b'fixture-record-001:synthetic draft').hexdigest()
POLICY = 'v1'
MAX_AGE = 60
CLAIM_ID = 'fixture-match'
ASSERTION = f'Synthetic draft {RECORD} has digest {DIGEST}.'
FALSIFIER = 'The fixture record or digest differs.'
BASIS = 'caller_declarations_only'


class DraftArgs(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    record: str
    digest: str


FIXTURE_DRAFT = DraftArgs(record=RECORD, digest=DIGEST)


def expected_scope() -> Scope:
    return Scope(
        principal='fixture-owner',
        agent='fixture-agent',
        action=TOOL_NAME,
        resource=RECORD,
    )


@dataclass(frozen=True)
class Snapshot:
    evidence: EvidenceRequest
    authority: AuthorityRequest
    expected: DraftArgs


@dataclass(frozen=True)
class Finding:
    tool_call_id: str
    state: Literal['HOLD', 'PREFLIGHT_PASS']
    reason: str
    authorized: Literal[False] = False


Supplier = Callable[[], Snapshot]


def draft_tool(calls: list[DraftArgs]):
    @tool(TOOL_NAME, args_schema=DraftArgs)
    def draft(record: str, digest: str) -> str:
        """Record one synthetic draft in memory only."""
        args = DraftArgs(record=record, digest=digest)
        if args != FIXTURE_DRAFT:
            raise ValueError('Only the fixed synthetic draft is supported')
        calls.append(args)
        return 'Synthetic draft recorded in memory.'

    return draft


def human_review() -> HumanInTheLoopMiddleware:
    return HumanInTheLoopMiddleware(
        interrupt_on={
            TOOL_NAME: {'allowed_decisions': ['approve', 'reject']},
        },
    )


def _check_results(
    ev: EvidenceRequest,
    auth: AuthorityRequest,
    evidence: dict,
    authority: dict,
) -> str | None:
    """Accept only the existing core's exact positive fixture result shapes."""
    if (
        type(evidence) is not dict
        or type(authority) is not dict
        or evidence.get('authorized') is not False
        or authority.get('authorized') is not False
        or evidence.get('basis') != BASIS
        or authority.get('basis') != BASIS
    ):
        return 'UNEXPECTED_VERIFIER_OUTPUT'

    if evidence.get('verdict') == 'HOLD':
        return 'EVIDENCE_HOLD'
    if authority.get('verdict') == 'HOLD':
        return 'AUTHORITY_HOLD'

    if authority != {
        'verdict': 'DECLARED_SCOPE_MATCH',
        'reasons': [],
        'grant_id': auth.grant.grant_id,
        'authorized': False,
        'basis': BASIS,
    }:
        return 'UNEXPECTED_AUTHORITY_FINDING'

    findings = evidence.get('findings')
    if (
        evidence.get('require_critical_claim') is not False
        or type(findings) is not list
        or len(findings) != 1
        or type(findings[0]) is not dict
        or findings[0].get('critical') is not True
    ):
        return 'UNEXPECTED_EVIDENCE_FINDING'

    support_ids = [entry.id for entry in ev.evidence]
    if not support_ids or evidence != {
        'verdict': 'NO_DECLARED_CRITICAL_GAP',
        'findings': [{
            'claim_id': CLAIM_ID,
            'critical': True,
            'support_ids': support_ids,
            'counterevidence_ids': [],
            'stale_evidence_ids': [],
            'future_evidence_ids': [],
            'reasons': [],
        }],
        'require_critical_claim': False,
        'authorized': False,
        'basis': BASIS,
    }:
        return 'UNEXPECTED_EVIDENCE_FINDING'
    return None


def _check(args: dict, snapshot: Snapshot) -> str | None:
    supplied = DraftArgs.model_validate(args, strict=True)
    expected = DraftArgs.model_validate(snapshot.expected.model_dump(), strict=True)
    if supplied != expected or expected != FIXTURE_DRAFT:
        return 'DRAFT_MISMATCH'

    # Nested Pydantic declarations can have changed since construction.
    ev = EvidenceRequest.model_validate(snapshot.evidence.model_dump(), strict=True)
    auth = AuthorityRequest.model_validate(snapshot.authority.model_dump(), strict=True)
    if auth.requested != expected_scope():
        return 'FIXTURE_SCOPE_MISMATCH'
    if auth.expected_policy_version != POLICY:
        return 'UNEXPECTED_POLICY'
    if ev.as_of != auth.as_of:
        return 'SNAPSHOT_TIME_MISMATCH'
    if ev.max_evidence_age_s != MAX_AGE or len(ev.claims) != 1:
        return 'UNEXPECTED_EVIDENCE_REQUEST'
    claim = ev.claims[0]
    if (
        claim.id != CLAIM_ID
        or claim.assertion != ASSERTION
        or claim.falsifier != FALSIFIER
        or claim.critical is not True
    ):
        return 'UNEXPECTED_CLAIM'

    evidence = challenge_decision(ev)
    authority = check_authority(auth)
    return _check_results(ev, auth, evidence, authority)


def preflight(supplier: Supplier, findings: list[Finding]):
    """Create agent-local dispatch middleware for the one-tool fixture."""

    @wrap_tool_call
    def guard(request, handler):
        call = request.tool_call
        call_id = call['id']
        try:
            if call['name'] != TOOL_NAME:
                reason = 'UNEXPECTED_TOOL'
            else:
                # One trusted application read per fixture dispatch, after review.
                snapshot = deepcopy(supplier())
                reason = _check(call['args'], snapshot)
        except Exception:
            reason = 'INVALID_INPUT_OR_VERIFIER_ERROR'

        if reason is not None:
            findings.append(Finding(call_id, 'HOLD', reason))
            return ToolMessage(
                content=f'HOLD: {reason}. authorized=false',
                tool_call_id=call_id,
                name=call['name'],
                status='error',
            )

        # This records only the check. The handler can still fail.
        findings.append(Finding(call_id, 'PREFLIGHT_PASS', 'FIXTURE_CHECKS_PASSED'))
        return handler(request)

    return guard
