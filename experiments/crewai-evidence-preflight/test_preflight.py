"""Offline integration tests using CrewAI's native function-call path."""

import os

os.environ['OTEL_SDK_DISABLED'] = 'true'
os.environ['CREWAI_DISABLE_TELEMETRY'] = 'true'

import ipaddress
import json
import socket
from dataclasses import replace
from importlib.metadata import version
from typing import Any
from unittest.mock import patch

import pytest


# Guard imports as well as kickoff. Restore socket methods after collection.
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex


def _local(sock: socket.socket, address: Any) -> None:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    host = address[0]
    if host == 'localhost':
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise OSError('External connections disabled for this test')


def _connect(sock: socket.socket, address: Any) -> None:
    _local(sock, address)
    return _original_connect(sock, address)


def _connect_ex(sock: socket.socket, address: Any) -> int:
    _local(sock, address)
    return _original_connect_ex(sock, address)


with patch.object(socket.socket, 'connect', _connect), patch.object(
    socket.socket, 'connect_ex', _connect_ex
):
    from crewai import Agent, BaseLLM
    import preflight as integration
    from petit_lapin_mcp.core import AuthorityRequest, EvidenceRequest
    from preflight import (
        DIGEST, RECORD, TOOL_NAME, DraftArgs, DraftTool, FixtureApproval, preflight,
    )


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket.socket, 'connect', _connect)
    monkeypatch.setattr(socket.socket, 'connect_ex', _connect_ex)


NOW = 1_800_000_000
ARGS = DraftArgs(record=RECORD, digest=DIGEST)
APPROVAL = FixtureApproval(
    approved=True,
    expected=ARGS,
    principal='fixture-owner',
    agent='fixture-agent',
    action=TOOL_NAME,
    resource=RECORD,
)


def evidence() -> EvidenceRequest:
    return EvidenceRequest.model_validate({
        'claims': [{
            'id': 'c1',
            'assertion': 'The synthetic record matches the fixture.',
            'falsifier': 'A different fixture digest.',
        }],
        'evidence': [{
            'id': 'e1', 'claim_id': 'c1', 'stance': 'supports',
            'source_ref': 'fixture:local', 'observed_at': NOW - 10,
        }],
        'as_of': NOW,
        'max_evidence_age_s': 60,
    })


def authority() -> AuthorityRequest:
    scope = APPROVAL.scope().model_dump()
    return AuthorityRequest.model_validate({
        'requested': scope,
        'grant': {
            **scope, 'grant_id': 'fixture-grant', 'valid_from': NOW - 100,
            'expires_at': NOW + 100, 'revoked': False,
            'policy_version': 'v1', 'requires_approval': False,
        },
        'as_of': NOW,
        'expected_policy_version': 'v1',
    })


class ScriptedLLM(BaseLLM):
    def __init__(self, arguments: dict[str, Any], name: str = TOOL_NAME) -> None:
        super().__init__(model='offline-fixture', temperature=0)
        self.arguments = arguments
        self.tool_name = name
        self.turns = 0

    def supports_function_calling(self) -> bool:
        return True

    def call(self, messages: Any, **kwargs: Any) -> Any:
        self.turns += 1
        if self.turns == 1:
            return [{
                'id': 'call_fixture_001',
                'type': 'function',
                'function': {
                    'name': self.tool_name,
                    'arguments': json.dumps(self.arguments),
                },
            }]
        return 'Fixture complete.'


def kickoff(tool: DraftTool, arguments: dict[str, Any]) -> None:
    agent = Agent(
        role='fixture-agent',
        goal='Exercise one synthetic draft call.',
        backstory='Offline integration fixture.',
        llm=ScriptedLLM(arguments, tool.name),
        tools=[tool],
        allow_delegation=False,
        verbose=False,
        max_iter=3,
        cache=False,
    )
    agent.kickoff('Call the fixture tool once, then finish.')


def test_versions() -> None:
    assert version('crewai') == '1.15.54'
    assert version('pydantic') == '2.14.4'


def test_draft() -> None:
    ev, auth = evidence(), authority()
    tool = DraftTool()
    with preflight(lambda: (ev, auth, APPROVAL)) as findings:
        kickoff(tool, ARGS.model_dump())
    assert tool.calls == (ARGS,)
    assert [f.state for f in findings] == ['DRAFT_ONLY']
    assert findings[0].authorized is False


@pytest.mark.parametrize('case', ['revoked', 'missing_evidence', 'unapproved', 'supplier_error'])
def test_change_after_registration_holds(case: str) -> None:
    ev, auth = evidence(), authority()
    approval = APPROVAL
    unavailable = False
    reads = 0

    def supply() -> tuple[EvidenceRequest, AuthorityRequest, FixtureApproval]:
        nonlocal reads
        reads += 1
        if unavailable:
            raise RuntimeError('Synthetic supplier failure')
        return ev, auth, approval

    tool = DraftTool()
    with preflight(supply) as findings:
        assert reads == 0
        if case == 'revoked':
            auth.grant.revoked = True
        elif case == 'missing_evidence':
            ev.evidence.clear()
        elif case == 'unapproved':
            approval = replace(APPROVAL, approved=False)
        elif case == 'supplier_error':
            unavailable = True
        kickoff(tool, ARGS.model_dump())
    assert reads == 1
    assert tool.calls == ()
    assert [f.state for f in findings] == ['HOLD']
    assert findings[0].authorized is False


def test_supplier_refreshes_between_calls() -> None:
    ev, auth = evidence(), authority()
    first, second = DraftTool(), DraftTool()
    with preflight(lambda: (ev, auth, APPROVAL)) as findings:
        kickoff(first, ARGS.model_dump())
        auth.grant.revoked = True
        kickoff(second, ARGS.model_dump())
    assert first.calls == (ARGS,)
    assert second.calls == ()
    assert [f.state for f in findings] == ['DRAFT_ONLY', 'HOLD']
    assert all(f.authorized is False for f in findings)


def test_without_hook_absent_evidence_still_drafts() -> None:
    ev = evidence()
    ev.evidence.clear()
    assert not ev.evidence
    # Without the hook, the tool receives only its ordinary draft arguments.
    tool = DraftTool()
    kickoff(tool, ARGS.model_dump())
    assert tool.calls == (ARGS,)


@pytest.mark.parametrize('case', [
    'stale', 'mixed_stale', 'future', 'contradiction', 'no_falsifier',
    'missing', 'record', 'digest', 'extra_evidence', 'extra_grant',
    'extra_approval', 'unapproved', 'expired', 'revoked', 'wrong_scope',
    'matching_but_unapproved_scope', 'policy', 'requires_approval',
    'challenge_error', 'authority_error',
])
def test_hold(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ev, auth = evidence(), authority()
    approval = APPROVAL
    args = ARGS.model_dump()
    item = ev.evidence[0]

    def fail(_: Any) -> None:
        raise RuntimeError('Synthetic verifier failure')

    if case == 'stale':
        item.observed_at = NOW - 61
    elif case == 'mixed_stale':
        ev.evidence.append(item.model_copy(update={'id': 'e2', 'observed_at': NOW - 61}))
    elif case == 'future':
        item.observed_at = NOW + 1
    elif case == 'contradiction':
        ev.evidence.append(item.model_copy(update={'id': 'e2', 'stance': 'contradicts'}))
    elif case == 'no_falsifier':
        ev.claims[0].falsifier = None
    elif case == 'missing':
        ev.evidence.clear()
    elif case == 'record':
        args['record'] = 'other-record'
    elif case == 'digest':
        args['digest'] = '0' * 64
    elif case.startswith('extra_'):
        args[case.removeprefix('extra_')] = 'agent-controlled'
    elif case == 'unapproved':
        approval = replace(APPROVAL, approved=False)
    elif case == 'expired':
        auth.grant.expires_at = NOW
    elif case == 'revoked':
        auth.grant.revoked = True
    elif case == 'wrong_scope':
        auth.grant.agent = 'other-agent'
    elif case == 'matching_but_unapproved_scope':
        auth.requested.agent = auth.grant.agent = 'other-agent'
    elif case == 'policy':
        auth.grant.policy_version = 'old'
    elif case == 'requires_approval':
        auth.grant.requires_approval = True
    elif case == 'challenge_error':
        monkeypatch.setattr(integration, 'challenge_decision', fail)
    elif case == 'authority_error':
        monkeypatch.setattr(integration, 'check_authority', fail)

    tool = DraftTool()
    with preflight(lambda: (ev, auth, approval)) as findings:
        kickoff(tool, args)
    assert tool.calls == ()
    assert [f.state for f in findings] == ['HOLD']
    assert findings[0].authorized is False


def test_unrelated_tool_and_cleanup() -> None:
    approval = replace(APPROVAL, approved=False)
    unrelated = DraftTool(name='unrelated_fixture_draft')
    with preflight(lambda: (evidence(), authority(), approval)) as findings:
        kickoff(unrelated, ARGS.model_dump())
    assert unrelated.calls == (ARGS,)
    assert findings == []

    # Registration must have been removed, even for the original name.
    tool = DraftTool()
    kickoff(tool, ARGS.model_dump())
    assert tool.calls == (ARGS,)
