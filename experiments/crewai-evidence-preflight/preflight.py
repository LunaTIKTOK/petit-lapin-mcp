"""Advisory preflight for one synthetic, in-memory CrewAI tool."""

import os

os.environ['OTEL_SDK_DISABLED'] = 'true'
os.environ['CREWAI_DISABLE_TELEMETRY'] = 'true'

from collections.abc import Callable, Iterator
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from crewai.hooks import (
    ToolCallHookContext,
    register_before_tool_call_hook,
    unregister_before_tool_call_hook,
)
from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, PrivateAttr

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


class DraftArgs(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    record: str
    digest: str


class DraftTool(BaseTool):
    name: str = TOOL_NAME
    description: str = 'Record a synthetic draft in memory only.'
    args_schema: type[BaseModel] = DraftArgs
    _calls: list[DraftArgs] = PrivateAttr(default_factory=list)

    @property
    def calls(self) -> tuple[DraftArgs, ...]:
        return tuple(self._calls)

    def _run(self, record: str, digest: str) -> str:
        self._calls.append(DraftArgs(record=record, digest=digest))
        return 'Synthetic draft recorded in memory.'


@dataclass(frozen=True)
class FixtureApproval:
    approved: bool
    expected: DraftArgs
    principal: str
    agent: str
    action: str
    resource: str

    def scope(self) -> Scope:
        return Scope(
            principal=self.principal,
            agent=self.agent,
            action=self.action,
            resource=self.resource,
        )


@dataclass(frozen=True)
class Finding:
    state: Literal['HOLD', 'DRAFT_ONLY']
    reason: str
    authorized: Literal[False] = False


FixtureSupplier = Callable[
    [], tuple[EvidenceRequest, AuthorityRequest, FixtureApproval]
]


@contextmanager
def preflight(supplier: FixtureSupplier) -> Iterator[list[Finding]]:
    """Install one named hook with a trusted application-owned supplier."""
    findings: list[Finding] = []

    def hold(reason: str) -> Literal[False]:
        findings.append(Finding('HOLD', reason))
        return False

    def before(context: ToolCallHookContext) -> bool | None:
        try:
            if context.tool_name != TOOL_NAME:
                return None

            # Read once per matching invocation, inside the fail-closed boundary.
            # This fixture copy provides no atomicity or TOCTOU guarantee.
            evidence, authority, approval = deepcopy(supplier())
            evidence_json = evidence.model_dump_json()
            authority_json = authority.model_dump_json()
            expected = approval.expected
            expected_scope = approval.scope()
            approved = approval.approved is True

            supplied = DraftArgs.model_validate(context.tool_input, strict=True)
            if not approved or supplied != expected:
                return hold('FIXTURE_APPROVAL_MISMATCH')
            if expected != DraftArgs(record=RECORD, digest=DIGEST):
                return hold('UNEXPECTED_FIXTURE')

            request = EvidenceRequest.model_validate_json(evidence_json)
            scope_request = AuthorityRequest.model_validate_json(authority_json)
            if scope_request.requested != expected_scope:
                return hold('FIXTURE_SCOPE_MISMATCH')
            if expected_scope.action != TOOL_NAME or expected_scope.resource != RECORD:
                return hold('UNEXPECTED_TARGET')
            if request.as_of != scope_request.as_of:
                return hold('SNAPSHOT_TIME_MISMATCH')

            evidence_result = challenge_decision(request)
            authority_result = check_authority(scope_request)
            if (
                evidence_result['authorized'] is not False
                or authority_result['authorized'] is not False
            ):
                return hold('UNEXPECTED_VERIFIER_OUTPUT')
            if evidence_result['verdict'] != 'NO_DECLARED_CRITICAL_GAP':
                return hold('EVIDENCE_HOLD')
            # The core reports stale items separately, even with fresh support.
            if any(
                item['stale_evidence_ids'] or item['reasons']
                for item in evidence_result['findings']
            ):
                return hold('EVIDENCE_FINDING')
            if authority_result['verdict'] != 'DECLARED_SCOPE_MATCH':
                return hold('AUTHORITY_HOLD')

            findings.append(Finding('DRAFT_ONLY', 'FIXTURE_CHECKS_PASSED'))
            return True
        except Exception:
            # CrewAI may swallow hook exceptions. Explicitly block this call.
            return hold('INVALID_INPUT_OR_VERIFIER_ERROR')

    register_before_tool_call_hook(before)
    try:
        yield findings
    finally:
        unregister_before_tool_call_hook(before)
