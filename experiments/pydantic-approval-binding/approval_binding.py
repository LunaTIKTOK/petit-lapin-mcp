"""Petit Lapin synthetic offline approval experiment. No authorization API."""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError
from pydantic_ai import Agent, DeferredToolRequests, RunContext
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from petit_lapin_mcp.core import AuthorityRequest, EvidenceRequest, challenge_decision, check_authority

TOOL = 'draft_note'
CALL = 'call-1'
OWNER = 'alice'
SESSION = 'session-1'
Draft = Literal['Hello', 'Thank you']
SCOPE = dict(principal=OWNER, agent='rabbit', action=TOOL, resource='local-draft')
BASIS = 'caller_declarations_only'
INVALID = (ValidationError, KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def initial_state():
    return dict(now=100, revision=1, policy='v1', grant_rev=1, evidence_rev=1,
                grant=dict(**SCOPE, grant_id='g1', valid_from=50, expires_at=300,
                           revoked=False, policy_version='v1', requires_approval=False),
                evidence=dict(claims=[dict(id='c1', assertion='Synthetic draft reviewed',
                                           falsifier='Review withdrawn')],
                              evidence=[dict(id='e1', claim_id='c1', stance='supports',
                                             source_ref='fixture', observed_at=95)],
                              max_evidence_age_s=30))


def finding(verdict, **fields):
    return dict(verdict=verdict, authorized=False, **fields)


def valid_id(value):
    return type(value) is str and bool(value.strip())


def draft_value(args):
    if (type(args) is not dict or set(args) != {'draft'}
            or type(args['draft']) is not str
            or args['draft'] not in ('Hello', 'Thank you')):
        raise ValueError('Invalid draft')
    return args['draft']


def checks(state, owner, tool):
    if (type(state) is not dict or not valid_id(state['policy'])
            or type(state['now']) is not int or state['now'] < 0
            or any(type(state[k]) is not int or state[k] < 1
                   for k in ('revision', 'grant_rev', 'evidence_rev'))
            or not valid_id(state['grant']['grant_id'])):
        raise ValueError('Invalid state')
    authority = check_authority(AuthorityRequest(
        requested={**SCOPE, 'principal': owner, 'action': tool}, grant=state['grant'],
        as_of=state['now'], expected_policy_version=state['policy']))
    evidence = challenge_decision(EvidenceRequest(**state['evidence'], as_of=state['now']))
    return dict(authority=authority, evidence=evidence)


def clean(reports, state):
    if type(reports) is not dict or set(reports) != {'authority', 'evidence'}:
        return False
    a, e = reports['authority'], reports['evidence']
    if any(type(r) is not dict or r.get('authorized') is not False
           or r.get('basis') != BASIS for r in (a, e)):
        return False
    findings = e.get('findings')
    return (a.get('verdict') == 'DECLARED_SCOPE_MATCH'
            and a.get('reasons') == []
            and a.get('grant_id') == state['grant']['grant_id']
            and state['grant']['requires_approval'] is False
            and e.get('verdict') == 'NO_DECLARED_CRITICAL_GAP'
            and e.get('require_critical_claim') is False
            and type(findings) is list and bool(findings)
            and len(findings) == len(state['evidence']['claims'])
            and all(type(f) is dict and bool(f)
                    and f.get('stale_evidence_ids') == []
                    and f.get('counterevidence_ids') == [] for f in findings))


def binding(state, owner, session, tool, call, draft, expiry):
    return encode(dict(owner=owner, session=session, tool=tool, call=call,
                       args={'draft': draft}, expiry=expiry,
                       snapshot={k: state[k] for k in ('revision', 'policy', 'grant_rev',
                                 'evidence_rev', 'grant', 'evidence')}))


@dataclass(frozen=True, slots=True)
class Review:
    exact: str
    call: str
    expiry: int

    @property
    def draft(self):
        return json.loads(self.exact)['args']['draft']


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.tx() as db:
            db.execute('CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY, body TEXT NOT NULL)')
            db.execute('INSERT OR IGNORE INTO state VALUES(1,?)', (encode(initial_state()),))
            db.execute('CREATE TABLE IF NOT EXISTS review(call TEXT PRIMARY KEY, exact TEXT NOT NULL, expiry INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0 CHECK(used IN (0,1)))')
            db.execute('CREATE TABLE IF NOT EXISTS effect(call TEXT PRIMARY KEY, result TEXT NOT NULL)')

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def current(db):
        row = db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if row is None:
            raise ValueError('Missing state')
        return json.loads(row[0])

    def trusted_change(self, change):
        with self.tx() as db:
            state = self.current(db)
            revision, now = state['revision'], state['now']
            before = encode({k: v for k, v in state.items() if k not in ('now', 'revision')})
            change(state)
            if type(state['now']) is not int or state['now'] < now:
                raise ValueError('Invalid clock')
            after = encode({k: v for k, v in state.items() if k not in ('now', 'revision')})
            state['revision'] = revision + int(before != after)
            db.execute('UPDATE state SET body=? WHERE id=1', (encode(state),))

    def prepare_review(self, pending, owner, session, expiry=120):
        # Freeze the server-held pause before presenting it to the fixture reviewer.
        if not isinstance(pending, DeferredToolRequests) or pending.calls:
            raise ValueError('Invalid pause')
        part, = pending.approvals
        call = part.tool_call_id
        if (part.tool_name != TOOL or not valid_id(call) or not valid_id(session)
                or owner != OWNER or type(expiry) is not int
                or not 0 < expiry < 2**63 or set(pending.validated_args) != {call}):
            raise ValueError('Invalid review')
        draft = draft_value(pending.validated_args[call])
        if draft_value(part.args_as_dict()) != draft:
            raise ValueError('Inconsistent pause')
        with self.tx() as db:
            state = self.current(db)
            if not clean(checks(state, owner, TOOL), state) or expiry <= state['now']:
                raise ValueError('Review held')
            return Review(binding(state, owner, session, TOOL, call, draft, expiry), call, expiry)

    def record_review(self, review, owner, session):
        # Trusted fixture decision over the exact snapshot previously displayed.
        if (type(review) is not Review or owner != OWNER or not valid_id(session)
                or not valid_id(review.call) or type(review.expiry) is not int
                or not 0 < review.expiry < 2**63 or type(review.exact) is not str):
            raise ValueError('Invalid review')
        draft = draft_value(json.loads(review.exact)['args'])
        with self.tx() as db:
            state = self.current(db)
            if (not clean(checks(state, owner, TOOL), state)
                    or review.expiry <= state['now']
                    or review.exact != binding(state, owner, session, TOOL, review.call,
                                               draft, review.expiry)):
                raise ValueError('Review changed or held')
            db.execute('INSERT INTO review(call,exact,expiry) VALUES(?,?,?)',
                       (review.call, review.exact, review.expiry))

    def execute(self, approved, owner, session, tool, call, args):
        if (approved is not True or not all(map(valid_id, (owner, session, tool, call)))
                or owner != OWNER or tool != TOOL):
            return finding('HOLD', reason='INVALID_CONTEXT')
        try:
            draft = draft_value(args)
        except INVALID:
            return finding('HOLD', reason='INVALID_CONTEXT')
        with self.tx() as db:
            try:
                state = self.current(db)
                reports = checks(state, owner, tool)
                if not clean(reports, state):
                    if (type(reports) is dict and set(reports) == {'authority', 'evidence'}
                            and all(type(r) is dict and r.get('authorized') is False
                                    and r.get('basis') == BASIS for r in reports.values())):
                        encode(reports)
                        return finding('HOLD', reason='CORE', **reports)
                    return finding('HOLD', reason='INVALID_REPORT')
                row = db.execute('SELECT exact,expiry,used FROM review WHERE call=?',
                                 (call,)).fetchone()
                if not row:
                    return finding('HOLD', reason='NO_REVIEW')
                exact, expiry, used = row
                if type(expiry) is not int or type(used) is not int or used not in (0, 1):
                    return finding('HOLD', reason='INVALID_REVIEW')
                if state['now'] >= expiry:
                    return finding('HOLD', reason='EXPIRED')
                if exact != binding(state, owner, session, tool, call, draft, expiry):
                    return finding('HOLD', reason='CHANGED')
                prior = db.execute('SELECT result FROM effect WHERE call=?', (call,)).fetchone()
                if used:
                    if prior is None:
                        return finding('HOLD', reason='MISSING_RESULT')
                    result = json.loads(prior[0])
                    if (type(result) is not dict
                            or set(result) != {'verdict', 'authorized', 'draft', 'call', 'authority', 'evidence'}
                            or result['verdict'] != 'DRAFT_RECORDED'
                            or result['authorized'] is not False or result['call'] != call
                            or result['draft'] != draft
                            or not clean({k: result[k] for k in ('authority', 'evidence')}, state)
                            or encode(result) != prior[0]):
                        return finding('HOLD', reason='INVALID_RESULT')
                    return result
                if prior is not None:
                    return finding('HOLD', reason='DUPLICATE')
                result = finding('DRAFT_RECORDED', draft=draft, call=call, **reports)
                payload = encode(result)
            except INVALID:
                return finding('HOLD', reason='UNKNOWN_STATE')
            updated = db.execute('UPDATE review SET used=1 WHERE call=? AND used=0', (call,))
            if updated.rowcount != 1:
                raise sqlite3.IntegrityError('Review consumption failed')
            inserted = db.execute('INSERT INTO effect VALUES(?,?)', (call, payload))
            if inserted.rowcount != 1:
                raise sqlite3.IntegrityError('Effect insertion failed')
            return result

    def effects(self):
        with self.tx() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT result FROM effect ORDER BY call')]


@dataclass(frozen=True)
class App:
    ledger: Ledger


def model(messages, info):
    if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
        return ModelResponse(parts=[TextPart('Finished')])
    return ModelResponse(parts=[ToolCallPart(TOOL, {'draft': 'Hello'}, tool_call_id=CALL)])


def make_agent(*, native_only=False):
    agent = Agent(FunctionModel(model), deps_type=App,
                  output_type=[str, DeferredToolRequests])

    @agent.tool(name=TOOL, requires_approval=True, strict=True)
    def draft_note(ctx: RunContext[App], draft: Draft) -> dict:
        if native_only:
            # Comparison fixture only. No guarded ledger write path is exposed here.
            if ctx.tool_call_approved is not True:
                return finding('HOLD', reason='NOT_APPROVED')
            return finding('NATIVE_DRAFT', draft=draft, call=ctx.tool_call_id)
        return ctx.deps.ledger.execute(ctx.tool_call_approved, ctx.user_id,
                                       ctx.conversation_id, TOOL, ctx.tool_call_id,
                                       {'draft': draft})

    return agent

