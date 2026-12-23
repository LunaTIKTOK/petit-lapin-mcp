import os

os.environ.update(PYDANTIC_AI_NO_VERSION_CHECK='1', PYDANTIC_AI_NO_BANNER='1',
                  OTEL_SDK_DISABLED='true', LOGFIRE_SEND_TO_LOGFIRE='false')

import asyncio
import json
import socket
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import FrozenInstanceError
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from pydantic_ai import DeferredToolRequests, DeferredToolResults, ToolApproved
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models import override_allow_model_requests

from approval_binding import App, CALL, Ledger, OWNER, SESSION, TOOL, checks, make_agent


class Pilot(unittest.TestCase):
    def setUp(self):
        # Allocate the Windows asyncio wakeup socketpair before blocking I/O.
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.addCleanup(asyncio.set_event_loop, None)
        self.addCleanup(loop.close)
        self.attempts = []

        def blocked(*args, **kwargs):
            self.attempts.append('network')
            raise AssertionError('Network disabled')

        for obj, name in ((socket, 'getaddrinfo'), (socket, 'gethostbyname'),
                          (socket, 'gethostbyname_ex'), (socket, 'gethostbyaddr'),
                          (socket, 'create_connection'), (socket.socket, 'connect'),
                          (socket.socket, 'connect_ex'), (socket.socket, 'sendto')):
            self.enterContext(patch.object(obj, name, blocked))
        self.enterContext(override_allow_model_requests(False))
        self.addCleanup(self.assertEqual, self.attempts, [])
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / 'pilot.sqlite'
        self.db = Ledger(self.path)
        self.pause()

    def pause(self, native_only=False):
        self.agent = make_agent(native_only=native_only)
        paused = self.agent.run_sync('Prepare a draft', deps=App(self.db),
                                     conversation_id=SESSION, user_id=OWNER)
        self.pending = paused.output
        self.history = paused.all_messages()
        self.assertIsInstance(self.pending, DeferredToolRequests)
        self.assertEqual(len(self.pending.approvals), 1)
        self.assertEqual(self.pending.approvals[0].tool_call_id, CALL)
        self.assertEqual(self.pending.validated_args[CALL], {'draft': 'Hello'})
        self.assertEqual(self.db.effects(), [])

    def review(self):
        review = self.db.prepare_review(self.pending, OWNER, SESSION)
        self.assertEqual(review.draft, 'Hello')
        self.db.record_review(review, OWNER, SESSION)
        return review

    def direct(self, ledger=None):
        return (ledger or self.db).execute(True, OWNER, SESSION, TOOL, CALL, {'draft': 'Hello'})

    def used(self):
        with self.db.tx() as db:
            return db.execute('SELECT used FROM review WHERE call=?', (CALL,)).fetchone()[0]

    def resume(self, decision=True, owner=OWNER, session=SESSION):
        result = self.agent.run_sync(message_history=deepcopy(self.history),
            deferred_tool_results=DeferredToolResults(approvals={CALL: decision}),
            deps=App(self.db), conversation_id=session, user_id=owner)
        self.assertEqual(result.output, 'Finished')
        parts = [p for m in result.all_messages() for p in m.parts
                 if isinstance(p, ToolReturnPart) and p.tool_call_id == CALL]
        self.assertEqual(len(parts), 1)
        return parts[0].content

    def hold(self, **kwargs):
        value = self.resume(**kwargs)
        self.assertEqual(value['verdict'], 'HOLD')
        self.assertIs(value['authorized'], False)
        self.assertEqual(self.db.effects(), [])
        return value

    def success(self, expected, **kwargs):
        value = self.resume(**kwargs)
        self.assertEqual(value['verdict'], 'DRAFT_RECORDED')
        self.assertEqual(value['draft'], expected)
        self.assertIs(value['authorized'], False)
        self.assertEqual(self.db.effects(), [value])
        return value

    def test_native_override(self):
        self.pause(native_only=True)
        value = self.resume(ToolApproved(override_args={'draft': 'Thank you'}))
        self.assertEqual(value, dict(verdict='NATIVE_DRAFT', draft='Thank you',
                                     call=CALL, authorized=False))
        self.assertEqual(self.db.effects(), [])

    def test_native_changed_evidence(self):
        self.pause(native_only=True)
        self.db.trusted_change(lambda s: s['evidence'].update(evidence=[]))
        with patch('approval_binding.checks', side_effect=AssertionError('Unexpected core check')):
            value = self.resume()
        self.assertEqual(value, dict(verdict='NATIVE_DRAFT', draft='Hello',
                                     call=CALL, authorized=False))
        self.assertEqual(self.db.effects(), [])

    def test_native_reject(self):
        self.pause(native_only=True)
        value = self.resume(False)
        self.assertTrue(value)
        self.assertNotIsInstance(value, dict)
        self.assertEqual(self.db.effects(), [])

    def test_unchanged_and_restart(self):
        self.review()
        first = self.success('Hello')
        for key in ('authority', 'evidence'):
            self.assertIs(first[key]['authorized'], False)
            self.assertEqual(first[key]['basis'], 'caller_declarations_only')
        self.db = Ledger(self.path)
        self.agent = make_agent()
        self.assertEqual(self.success('Hello'), first)
        changed = self.resume(ToolApproved(override_args={'draft': 'Thank you'}))
        self.assertEqual(changed['verdict'], 'HOLD')
        self.assertEqual(self.db.effects(), [first])

    def test_override(self):
        self.review()
        self.assertEqual(self.hold(decision=ToolApproved(
            override_args={'draft': 'Thank you'}))['reason'], 'CHANGED')
        self.assertEqual(self.used(), 0)

    def test_frozen_review(self):
        review = self.db.prepare_review(self.pending, OWNER, SESSION)
        self.assertEqual(review.draft, 'Hello')
        with self.assertRaises(FrozenInstanceError):
            review.exact = '{}'
        self.pending.validated_args[CALL]['draft'] = 'Thank you'
        self.db.record_review(review, OWNER, SESSION)
        self.assertEqual(review.draft, 'Hello')
        changed = self.db.execute(True, OWNER, SESSION, TOOL, CALL, {'draft': 'Thank you'})
        self.assertEqual(changed['verdict'], 'HOLD')
        self.assertEqual(self.direct()['draft'], 'Hello')

    def test_change_before_record(self):
        review = self.db.prepare_review(self.pending, OWNER, SESSION)
        self.db.trusted_change(lambda s: s.update(grant_rev=2))
        with self.assertRaises(ValueError):
            self.db.record_review(review, OWNER, SESSION)
        self.assertEqual(self.hold()['reason'], 'NO_REVIEW')

    def test_missing_review(self):
        self.assertEqual(self.hold()['reason'], 'NO_REVIEW')

    def test_revoked(self):
        self.review()
        self.db.trusted_change(lambda s: s['grant'].update(revoked=True))
        self.assertIn('DECLARED_REVOKED', self.hold()['authority']['reasons'])

    def test_stale(self):
        self.review()
        self.db.trusted_change(lambda s: s['evidence']['evidence'][0].update(observed_at=1))
        self.assertEqual(self.hold()['evidence']['findings'][0]['stale_evidence_ids'], ['e1'])

    def test_contradiction(self):
        self.review()
        self.db.trusted_change(lambda s: s['evidence']['evidence'][0].update(stance='contradicts'))
        self.assertEqual(self.hold()['evidence']['findings'][0]['counterevidence_ids'], ['e1'])

    def test_grant_revision(self):
        self.review()
        self.db.trusted_change(lambda s: s.update(grant_rev=2))
        self.assertEqual(self.hold()['reason'], 'CHANGED')

    def test_evidence_revision(self):
        self.review()
        self.db.trusted_change(lambda s: s.update(evidence_rev=2))
        self.assertEqual(self.hold()['reason'], 'CHANGED')

    def test_change_then_restore(self):
        self.review()
        self.db.trusted_change(lambda s: s['grant'].update(revoked=True))
        self.db.trusted_change(lambda s: s['grant'].update(revoked=False))
        self.assertEqual(self.hold()['reason'], 'CHANGED')

    def test_policy(self):
        self.review()
        self.db.trusted_change(lambda s: s.update(policy='v2'))
        self.hold()

    def test_expired(self):
        self.review()
        self.db.trusted_change(lambda s: s.update(now=120))
        self.assertEqual(self.hold()['reason'], 'EXPIRED')

    def test_clock_progress(self):
        self.review()
        self.db.trusted_change(lambda s: s.update(now=101))
        with self.assertRaises(ValueError):
            self.db.trusted_change(lambda s: s.update(now=100))
        self.success('Hello')

    def test_principal(self):
        self.review()
        self.hold(owner='bob')

    def test_session(self):
        self.review()
        self.hold(session='session-2')

    def test_unknown(self):
        self.review()
        self.db.trusted_change(lambda s: s.pop('grant'))
        self.assertEqual(self.hold()['reason'], 'UNKNOWN_STATE')

    def test_ledger_context(self):
        self.review()
        for approved, tool, call in ((False, TOOL, CALL), (True, 'other', CALL),
                                     (True, TOOL, 'other-call'), (1, TOOL, CALL)):
            result = self.db.execute(approved, OWNER, SESSION, tool, call, {'draft': 'Hello'})
            self.assertEqual(result['verdict'], 'HOLD')
            self.assertIs(result['authorized'], False)
            self.assertEqual(self.db.effects(), [])

    def test_malformed_reports(self):
        self.review()
        with self.db.tx() as db:
            good = checks(self.db.current(db), OWNER, TOOL)
        cases = [None, {}, {'authority': None, 'evidence': None}]
        for key, field, value in (('authority', 'authorized', 0),
                                  ('authority', 'reasons', ['unexpected']),
                                  ('authority', 'grant_id', 'other'),
                                  ('evidence', 'basis', 'other'),
                                  ('evidence', 'findings', []),
                                  ('evidence', 'findings', [{}]),
                                  ('evidence', 'require_critical_claim', None)):
            bad = deepcopy(good)
            bad[key][field] = value
            cases.append(bad)
        for key in good:
            for field in good[key]:
                if field in ('verdict', 'authorized', 'basis', 'grant_id', 'reasons',
                             'findings', 'require_critical_claim'):
                    bad = deepcopy(good)
                    del bad[key][field]
                    cases.append(bad)
        for bad in cases:
            with self.subTest(report=bad), patch('approval_binding.checks', return_value=bad):
                self.assertEqual(self.direct()['verdict'], 'HOLD')
                self.assertEqual(self.used(), 0)
                self.assertEqual(self.db.effects(), [])

    def test_missing_and_malformed_replay_result(self):
        self.review()
        first = self.direct()
        self.assertEqual(first['verdict'], 'DRAFT_RECORDED')
        for payload in ('{', 'null', '{}', json.dumps({**first, 'authorized': True}),
                        json.dumps({**first, 'draft': 'Thank you'})):
            with self.db.tx() as db:
                db.execute('UPDATE effect SET result=? WHERE call=?', (payload, CALL))
            self.assertEqual(self.direct()['verdict'], 'HOLD')
        with self.db.tx() as db:
            db.execute('DELETE FROM effect WHERE call=?', (CALL,))
        self.assertEqual(self.direct()['reason'], 'MISSING_RESULT')
        self.assertEqual(self.db.effects(), [])

    def test_existing_effect_does_not_consume_review(self):
        self.review()
        with self.db.tx() as db:
            db.execute('INSERT INTO effect VALUES(?,?)', (CALL, '{}'))
        self.assertEqual(self.direct()['reason'], 'DUPLICATE')
        self.assertEqual(self.used(), 0)

    def test_concurrent_identical_replays(self):
        self.review()
        ledgers = [Ledger(self.path) for _ in range(4)]
        barrier = Barrier(len(ledgers))

        def attempt(ledger):
            barrier.wait(timeout=10)
            return self.direct(ledger)

        with ThreadPoolExecutor(max_workers=len(ledgers)) as pool:
            results = list(pool.map(attempt, ledgers))
        self.assertEqual(results[0]['verdict'], 'DRAFT_RECORDED')
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(self.db.effects(), [results[0]])
        self.assertEqual(self.used(), 1)

    def test_interrupted_transaction_before_effect(self):
        self.review()
        with self.db.tx() as db:
            db.execute('''CREATE TRIGGER interrupt_effect BEFORE INSERT ON effect
                          WHEN (SELECT used FROM review WHERE call=NEW.call)=1
                          BEGIN SELECT RAISE(ABORT, 'interrupted before effect'); END''')
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'interrupted before effect'):
            self.direct()
        self.db = Ledger(self.path)
        self.assertEqual(self.used(), 0)
        self.assertEqual(self.db.effects(), [])
        with self.db.tx() as db:
            db.execute('DROP TRIGGER interrupt_effect')
        result = self.direct()
        self.assertEqual(result['verdict'], 'DRAFT_RECORDED')
        self.assertEqual(self.used(), 1)
        self.assertEqual(self.db.effects(), [result])


if __name__ == '__main__':
    unittest.main()

