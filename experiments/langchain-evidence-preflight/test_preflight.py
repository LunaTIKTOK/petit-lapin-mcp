"""Offline native LangChain integration tests. SPDX-License-Identifier: MIT"""

import os

os.environ['OTEL_SDK_DISABLED'] = 'true'
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING_V2'] = 'false'
os.environ['LANGGRAPH_CLI_NO_ANALYTICS'] = '1'

import socket
import sys
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from importlib.metadata import version
from unittest.mock import patch


@contextmanager
def offline():
    attempts = []

    def deny(*args, **kwargs):
        attempts.append('network')
        raise OSError('Network disabled for offline integration tests')

    with ExitStack() as stack:
        for target, names in (
            (socket, ('create_connection', 'getaddrinfo', 'gethostbyname',
                      'gethostbyname_ex', 'gethostbyaddr')),
            (socket.socket, ('connect', 'connect_ex', 'sendto')),
        ):
            for name in names:
                stack.enter_context(patch.object(target, name, deny))
        yield
        if attempts:
            raise AssertionError('Unexpected network access attempt')


with offline():
    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage, ToolMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    import preflight as integration
    from petit_lapin_mcp.core import AuthorityRequest, EvidenceRequest
    from preflight import (
        ASSERTION, CLAIM_ID, DIGEST, FALSIFIER, MAX_AGE, POLICY, RECORD,
        TOOL_NAME, DraftArgs, Snapshot, draft_tool, expected_scope,
        human_review, preflight,
    )


NOW = 1_800_000_000
ARGS = DraftArgs(record=RECORD, digest=DIGEST)
CALL_ID = 'call_fixture_001'


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def snapshot() -> Snapshot:
    scope = expected_scope().model_dump()
    evidence = EvidenceRequest.model_validate({
        'claims': [{
            'id': CLAIM_ID,
            'assertion': ASSERTION,
            'falsifier': FALSIFIER,
        }],
        'evidence': [{
            'id': 'e1', 'claim_id': CLAIM_ID, 'stance': 'supports',
            'source_ref': 'fixture:local', 'observed_at': NOW - 10,
        }],
        'as_of': NOW,
        'max_evidence_age_s': MAX_AGE,
    })
    authority = AuthorityRequest.model_validate({
        'requested': scope,
        'grant': {
            **scope, 'grant_id': 'fixture-grant',
            'valid_from': NOW - 100, 'expires_at': NOW + 100,
            'revoked': False, 'policy_version': POLICY,
            'requires_approval': False,
        },
        'as_of': NOW,
        'expected_policy_version': POLICY,
    })
    return Snapshot(evidence, authority, ARGS)


def scripted_call(args, call_id=CALL_ID):
    return {
        'name': TOOL_NAME,
        'args': args,
        'id': call_id,
        'type': 'tool_call',
    }


class Fixture:
    def __init__(self, args=None, guarded=True, rounds=1):
        self.current = snapshot()
        self.calls = []
        self.findings = []
        self.reads = 0
        self.unavailable = False
        self.config = {'configurable': {'thread_id': 'fixture-thread'}}
        arguments = ARGS.model_dump() if args is None else args
        responses = [
            AIMessage(content='', tool_calls=[scripted_call(
                arguments, CALL_ID if i == 0 else f'call_fixture_{i + 1:03d}',
            )])
            for i in range(rounds)
        ]
        responses.append(AIMessage(content='Fixture complete.'))
        middleware = [human_review()]
        if guarded:
            middleware.append(preflight(self.supply, self.findings))
        self.agent = create_agent(
            model=ScriptedModel(responses=responses),
            tools=[draft_tool(self.calls)],
            middleware=middleware,
            checkpointer=InMemorySaver(),
        )

    def supply(self):
        self.reads += 1
        if self.unavailable:
            raise RuntimeError('Synthetic supplier failure')
        return self.current

    def start(self):
        return self.agent.invoke(
            {'messages': [{'role': 'user', 'content': 'Run the fixture.'}]},
            self.config,
        )

    def approve(self):
        return self.agent.invoke(
            Command(resume={'decisions': [{'type': 'approve'}]}),
            self.config,
        )

    def reject(self):
        return self.agent.invoke(
            Command(resume={'decisions': [{'type': 'reject', 'message': 'Declined.'}]}),
            self.config,
        )


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != 'win32' or sys.version_info[:2] != (3, 13):
            raise RuntimeError('This experiment requires Windows Python 3.13')
        for package, expected in (
            ('langchain', '1.7.1'),
            ('langchain-core', '1.9.6'),
            ('langgraph', '1.3.6'),
            ('pydantic', '2.14.4'),
        ):
            actual = version(package)
            if actual != expected:
                raise RuntimeError(f'{package} must be {expected}, found {actual}')
        cls.enterClassContext(offline())

    def pause(self, fixture):
        result = fixture.start()
        self.assertEqual(len(result['__interrupt__']), 1)
        value = result['__interrupt__'][0].value
        self.assertEqual(len(value['action_requests']), 1)
        self.assertEqual(value['action_requests'][0]['name'], TOOL_NAME)
        self.assertEqual(
            set(value['review_configs'][0]['allowed_decisions']),
            {'approve', 'reject'},
        )
        self.assertEqual(fixture.calls, [])
        self.assertEqual(fixture.findings, [])
        self.assertEqual(fixture.reads, 0)

    def completed(self, result):
        self.assertFalse(result.get('__interrupt__'))
        self.assertEqual(result['messages'][-1].content, 'Fixture complete.')
        return [m for m in result['messages'] if isinstance(m, ToolMessage)]

    def held(self, fixture, reason=None):
        messages = self.completed(fixture.approve())
        self.assertEqual(fixture.calls, [])
        self.assertEqual(fixture.reads, 1)
        self.assertEqual(len(fixture.findings), 1)
        finding = fixture.findings[0]
        self.assertEqual(finding.state, 'HOLD')
        self.assertIs(finding.authorized, False)
        self.assertEqual(finding.tool_call_id, CALL_ID)
        if reason is not None:
            self.assertEqual(finding.reason, reason)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].tool_call_id, CALL_ID)
        self.assertEqual(messages[0].name, TOOL_NAME)
        self.assertEqual(messages[0].status, 'error')
        self.assertEqual(
            messages[0].content,
            f'HOLD: {finding.reason}. authorized=false',
        )

    def drafted(self, fixture):
        messages = self.completed(fixture.approve())
        self.assertEqual(fixture.calls, [ARGS])
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].tool_call_id, CALL_ID)
        self.assertEqual(messages[0].content, 'Synthetic draft recorded in memory.')
        self.assertEqual(fixture.reads, 1)
        self.assertEqual([f.state for f in fixture.findings], ['PREFLIGHT_PASS'])
        self.assertEqual(fixture.findings[0].tool_call_id, CALL_ID)
        self.assertIs(fixture.findings[0].authorized, False)

    def test_native_approval_only_executes_after_change(self):
        for change in ('revoked', 'missing'):
            with self.subTest(change=change):
                fixture = Fixture(guarded=False)
                self.pause(fixture)
                if change == 'revoked':
                    fixture.current.authority.grant.revoked = True
                else:
                    fixture.current.evidence.evidence.clear()
                messages = self.completed(fixture.approve())
                self.assertEqual(fixture.calls, [ARGS])
                self.assertEqual(len(messages), 1)
                self.assertEqual(messages[0].tool_call_id, CALL_ID)
                self.assertEqual(messages[0].content, 'Synthetic draft recorded in memory.')
                self.assertEqual(fixture.reads, 0)
                self.assertEqual(fixture.findings, [])

    def test_guarded_unchanged_executes_once(self):
        fixture = Fixture()
        self.pause(fixture)
        self.drafted(fixture)

    def test_changes_after_interrupt_hold(self):
        for case in (
            'revoked', 'missing', 'stale', 'mixed_stale', 'future',
            'contradiction', 'no_falsifier', 'changed_claim', 'expired',
            'not_yet_valid', 'wrong_scope', 'matching_wrong_scope',
            'policy', 'matching_wrong_policy', 'requires_approval',
            'time_mismatch', 'changed_draft', 'supplier_error',
            'age_limit_changed', 'duplicate_evidence', 'elapsed_declared_time',
        ):
            with self.subTest(case=case):
                fixture = Fixture()
                self.pause(fixture)
                ev = fixture.current.evidence
                auth = fixture.current.authority
                item = ev.evidence[0]
                if case == 'revoked':
                    auth.grant.revoked = True
                elif case == 'missing':
                    ev.evidence.clear()
                elif case == 'stale':
                    item.observed_at = NOW - MAX_AGE - 1
                elif case == 'mixed_stale':
                    ev.evidence.append(item.model_copy(update={
                        'id': 'e2', 'observed_at': NOW - MAX_AGE - 1,
                    }))
                elif case == 'future':
                    item.observed_at = NOW + 1
                elif case == 'contradiction':
                    ev.evidence.append(item.model_copy(update={
                        'id': 'e2', 'stance': 'contradicts',
                    }))
                elif case == 'no_falsifier':
                    ev.claims[0].falsifier = None
                elif case == 'changed_claim':
                    ev.claims[0].assertion = 'An unrelated assertion.'
                elif case == 'expired':
                    auth.grant.expires_at = NOW
                elif case == 'not_yet_valid':
                    auth.grant.valid_from = NOW + 1
                elif case == 'wrong_scope':
                    auth.grant.resource = 'other-record'
                elif case == 'matching_wrong_scope':
                    auth.requested.agent = auth.grant.agent = 'other-agent'
                elif case == 'policy':
                    auth.grant.policy_version = 'old'
                elif case == 'matching_wrong_policy':
                    auth.expected_policy_version = auth.grant.policy_version = 'old'
                elif case == 'requires_approval':
                    auth.grant.requires_approval = True
                elif case == 'time_mismatch':
                    auth.as_of += 1
                elif case == 'changed_draft':
                    fixture.current = replace(
                        fixture.current,
                        expected=DraftArgs(record=RECORD, digest='0' * 64),
                    )
                elif case == 'supplier_error':
                    fixture.unavailable = True
                elif case == 'age_limit_changed':
                    ev.max_evidence_age_s = MAX_AGE + 1
                elif case == 'duplicate_evidence':
                    ev.evidence.append(item.model_copy())
                elif case == 'elapsed_declared_time':
                    ev.as_of = auth.as_of = NOW + MAX_AGE
                self.held(fixture)

    def test_invalid_model_arguments_hold(self):
        valid = ARGS.model_dump()
        for args in (
            {**valid, 'record': 'other-record'},
            {**valid, 'digest': '0' * 64},
            {**valid, 'record': 123},
            {**valid, 'digest': None},
            {'record': RECORD},
            {},
            {**valid, 'evidence': []},
            {**valid, 'grant': {}},
            {**valid, 'approved': True},
            {**valid, 'as_of': NOW},
        ):
            with self.subTest(args=args):
                fixture = Fixture(args=args)
                self.pause(fixture)
                self.held(fixture)

    def test_verifier_failure_and_unknown_output_hold(self):
        for name in ('challenge_decision', 'check_authority'):
            for case in ('exception', 'unknown', 'authorized', 'missing',
                         'numeric_false', 'wrong_basis', 'non_mapping', 'extra'):
                with self.subTest(verifier=name, case=case):
                    fixture = Fixture()
                    self.pause(fixture)
                    original = getattr(integration, name)

                    def broken(request):
                        if case == 'exception':
                            raise RuntimeError('Synthetic verifier failure')
                        if case == 'non_mapping':
                            return None
                        result = original(request)
                        if case == 'unknown':
                            result['verdict'] = 'UNKNOWN'
                        elif case == 'authorized':
                            result['authorized'] = True
                        elif case == 'missing':
                            del result['authorized']
                        elif case == 'numeric_false':
                            result['authorized'] = 0
                        elif case == 'wrong_basis':
                            result['basis'] = 'verified_authority'
                        elif case == 'extra':
                            result['unexpected'] = True
                        return result

                    with patch.object(integration, name, broken):
                        self.held(fixture)

    def test_inconsistent_positive_results_hold(self):
        cases = (
            ('challenge_decision', 'findings', []),
            ('challenge_decision', 'findings', [None]),
            ('challenge_decision', 'require_critical_claim', 0),
            ('check_authority', 'grant_id', 'unrelated-grant'),
            ('check_authority', 'reasons', ['DECLARED_REVOKED']),
        )
        for name, field, value in cases:
            with self.subTest(verifier=name, field=field, value=value):
                fixture = Fixture()
                self.pause(fixture)
                original = getattr(integration, name)

                def inconsistent(request):
                    result = original(request)
                    result[field] = value
                    return result

                reason = (
                    'UNEXPECTED_EVIDENCE_FINDING'
                    if name == 'challenge_decision'
                    else 'UNEXPECTED_AUTHORITY_FINDING'
                )
                with patch.object(integration, name, inconsistent):
                    self.held(fixture, reason)

        for field, value in (
            ('claim_id', 'other-claim'),
            ('critical', 1),
            ('support_ids', []),
            ('support_ids', ['unrelated-evidence']),
            ('counterevidence_ids', ['e1']),
            ('stale_evidence_ids', ['e1']),
            ('future_evidence_ids', ['e1']),
            ('reasons', ['NO_FRESH_DECLARED_SUPPORT']),
            ('unexpected', True),
        ):
            with self.subTest(finding_field=field, value=value):
                fixture = Fixture()
                self.pause(fixture)
                original = integration.challenge_decision

                def inconsistent_finding(request):
                    result = original(request)
                    result['findings'][0][field] = value
                    return result

                with patch.object(integration, 'challenge_decision', inconsistent_finding):
                    self.held(fixture, 'UNEXPECTED_EVIDENCE_FINDING')

    def test_human_rejection_never_dispatches(self):
        fixture = Fixture()
        self.pause(fixture)
        messages = self.completed(fixture.reject())
        self.assertEqual(fixture.calls, [])
        self.assertEqual(fixture.reads, 0)
        self.assertEqual(fixture.findings, [])
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].tool_call_id, CALL_ID)
        self.assertIn('Declined.', messages[0].content)

    def test_supplier_refreshes_on_second_dispatch(self):
        for change in ('revoked', 'replaced_evidence'):
            with self.subTest(change=change):
                fixture = Fixture(rounds=2)
                self.pause(fixture)
                second_pause = fixture.approve()
                self.assertEqual(len(second_pause['__interrupt__']), 1)
                self.assertEqual(fixture.calls, [ARGS])
                self.assertEqual(fixture.reads, 1)
                if change == 'revoked':
                    fixture.current.authority.grant.revoked = True
                else:
                    replacement = snapshot()
                    replacement.evidence.evidence[0].stance = 'contradicts'
                    fixture.current = replacement
                messages = self.completed(fixture.approve())
                self.assertEqual(fixture.calls, [ARGS])
                self.assertEqual(fixture.reads, 2)
                self.assertEqual(
                    [f.state for f in fixture.findings],
                    ['PREFLIGHT_PASS', 'HOLD'],
                )
                self.assertEqual(
                    [f.tool_call_id for f in fixture.findings],
                    [CALL_ID, 'call_fixture_002'],
                )
                self.assertTrue(all(f.authorized is False for f in fixture.findings))
                self.assertEqual(len(messages), 2)
                self.assertEqual(messages[-1].tool_call_id, 'call_fixture_002')
                self.assertEqual(messages[-1].status, 'error')
                self.assertIn('HOLD', messages[-1].content)

    def test_independent_agents_and_checkpointers(self):
        first, second = Fixture(), Fixture()
        self.pause(first)
        self.pause(second)
        first.current.evidence.evidence.clear()
        self.drafted(second)
        self.held(first)
        self.assertEqual(second.calls, [ARGS])
        self.assertEqual(second.reads, 1)


if __name__ == '__main__':
    unittest.main()
