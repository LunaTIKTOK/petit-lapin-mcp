"""Deterministic checks over caller declarations; never an authorization API."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9:_./-]{0,95}$")
]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
Epoch = Annotated[int, Field(ge=0, le=253402300799)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Claim(Strict):
    id: Identifier
    assertion: Text
    critical: bool = True
    falsifier: Text | None = None


class Evidence(Strict):
    id: Identifier
    claim_id: Identifier
    stance: Literal["supports", "contradicts"]
    source_ref: Text
    observed_at: Epoch


class EvidenceRequest(Strict):
    claims: Annotated[list[Claim], Field(min_length=1, max_length=32)]
    evidence: Annotated[list[Evidence], Field(max_length=64)]
    as_of: Epoch
    max_evidence_age_s: Annotated[int, Field(gt=0, le=31536000)]

    @model_validator(mode="after")
    def check_links(self):
        claim_ids = {c.id for c in self.claims}
        if len(claim_ids) != len(self.claims):
            raise ValueError("duplicate claim IDs")
        if len({e.id for e in self.evidence}) != len(self.evidence):
            raise ValueError("duplicate evidence IDs")
        if any(e.claim_id not in claim_ids for e in self.evidence):
            raise ValueError("evidence references an unknown claim")
        return self


class Scope(Strict):
    principal: Identifier
    agent: Identifier
    action: Identifier
    resource: Identifier


class DeclaredGrant(Scope):
    grant_id: Identifier
    valid_from: Epoch
    expires_at: Epoch
    revoked: bool
    policy_version: Identifier
    requires_approval: bool

    @model_validator(mode="after")
    def check_times(self):
        if self.expires_at <= self.valid_from:
            raise ValueError("grant expiration must follow its start")
        return self


class AuthorityRequest(Strict):
    requested: Scope
    grant: DeclaredGrant
    as_of: Epoch
    expected_policy_version: Identifier


def evidence_finding(
    claim: Claim, evidence: list[Evidence], as_of: int, max_age: int
) -> dict:
    support_ids, counter_ids, stale_ids, future_ids = [], [], [], []
    for item in evidence:
        age = as_of - item.observed_at
        if item.stance == "contradicts":
            # Freshness is reported separately; never hide a contradiction.
            counter_ids.append(item.id)
        elif 0 <= age <= max_age:
            support_ids.append(item.id)
        if age < 0:
            future_ids.append(item.id)
        elif age > max_age:
            stale_ids.append(item.id)

    reasons = []
    if not support_ids:
        reasons.append("NO_FRESH_DECLARED_SUPPORT")
    if counter_ids:
        reasons.append("DECLARED_COUNTEREVIDENCE")
    if claim.falsifier is None:
        reasons.append("NO_DECLARED_FALSIFIER")
    if future_ids:
        reasons.append("FUTURE_EVIDENCE_TIMESTAMP")
    return {
        "claim_id": claim.id,
        "critical": claim.critical,
        "support_ids": support_ids,
        "counterevidence_ids": counter_ids,
        "stale_evidence_ids": stale_ids,
        "future_evidence_ids": future_ids,
        "reasons": reasons,
    }


def challenge_decision(request: EvidenceRequest) -> dict:
    """Report support, contradictions, missing falsifiers, and stale evidence."""
    evidence_by_claim: dict[str, list[Evidence]] = {
        claim.id: [] for claim in request.claims
    }
    for item in request.evidence:
        evidence_by_claim[item.claim_id].append(item)

    findings = [
        evidence_finding(
            claim,
            evidence_by_claim[claim.id],
            request.as_of,
            request.max_evidence_age_s,
        )
        for claim in request.claims
    ]
    critical_findings = [finding for finding in findings if finding["critical"]]
    hold = not critical_findings or any(
        finding["reasons"] for finding in critical_findings
    )
    return {
        "verdict": "HOLD" if hold else "NO_DECLARED_CRITICAL_GAP",
        "findings": findings,
        "require_critical_claim": not critical_findings,
        "authorized": False,
        "basis": "caller_declarations_only",
    }


def check_authority(request: AuthorityRequest) -> dict:
    """Compare a requested action to one declared grant without granting permission."""
    grant = request.grant
    reasons = [
        f"{field.upper()}_MISMATCH"
        for field in ("principal", "agent", "action", "resource")
        if getattr(request.requested, field) != getattr(grant, field)
    ]
    if grant.revoked:
        reasons.append("DECLARED_REVOKED")
    if not grant.valid_from <= request.as_of < grant.expires_at:
        reasons.append("OUTSIDE_DECLARED_VALIDITY")
    if grant.policy_version != request.expected_policy_version:
        reasons.append("POLICY_VERSION_MISMATCH")
    if grant.requires_approval:
        reasons.append("APPROVAL_NOT_VERIFIED")
    return {
        "verdict": "HOLD" if reasons else "DECLARED_SCOPE_MATCH",
        "reasons": reasons,
        "grant_id": grant.grant_id,
        "authorized": False,
        "basis": "caller_declarations_only",
    }
