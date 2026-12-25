"""Checks on a diagnosis. Plain code decides; no model is asked."""

import re

from pydantic import BaseModel, Field

from provefirst.ledger import Evidence, Ledger, Status

# Not counting the component's name. "replicas: 0" is short and still says something.
SHORTEST_QUOTE = 8


class Citation(BaseModel):
    evidence_id: str = Field(description="For example E4")
    quote: str = Field(description="Text copied from that result, on one line")


class Diagnosis(BaseModel):
    component: str = Field(
        pattern=r"^\w+/\S+$", description="The faulty component, as kind/name from the list"
    )
    cause: str = Field(description="One cause from the list")
    symptom: Citation | None = Field(
        default=None, description="Shows what is going wrong. Leave out if you didn't find it."
    )
    state: Citation | None = Field(
        default=None,
        description="A direct reading of the component's own state or configuration that shows the "
        "cause. Not a log line or an event. Leave out if you didn't find it.",
    )

    @property
    def name(self) -> str:
        return self.component.rpartition("/")[2]


def _plain(text: str) -> str:
    """Undo formatting that a model changes when it copies: line breaks, spacing and escapes."""
    return " ".join(re.sub(r"\\[nrt]", " ", text).replace("\\", "").split())


def _seen(ledger: Ledger, case_id: str, evidence_id: str, output: str) -> list[str]:
    """The stretches of an output that the agent was shown, with touching ones joined."""
    joined: list[list[int]] = []
    for start, stop in sorted(ledger.shown(case_id, evidence_id)):
        if joined and start <= joined[-1][1]:
            joined[-1][1] = max(joined[-1][1], stop)
        else:
            joined.append([start, stop])
    return [output[start:stop] for start, stop in joined]


def _names(name: str, texts: list[str]) -> bool:
    # A pod called ts-order-7c9f is about ts-order. worker-10 isn't about worker-1.
    return any(re.search(rf"(?<![\w-]){re.escape(name)}(?!\w)", text) for text in texts)


def _used_by(ledger: Ledger, case_id: str, evidence: Evidence, component: str) -> bool:
    """Whether this is a secret or config map that the component's own configuration names.

    The agent must have been shown the configuration that names it.
    """
    kind = str(evidence.arguments.get("resource_type", "")).lower()
    name = evidence.arguments.get("name")
    if not name or not kind.startswith(("secret", "configmap")):
        return False
    whole_name = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
    return any(
        whole_name.search(part)
        for other in ledger.all_evidence(case_id)
        if other.kind == "state" and _names(component, [*map(str, other.arguments.values())])
        for part in _seen(ledger, case_id, other.id, other.output)
    )


def _problem(ledger: Ledger, case_id: str, diagnosis: Diagnosis, role: str) -> str:
    citation: Citation = getattr(diagnosis, role)
    evidence = ledger.evidence(case_id, citation.evidence_id)
    if evidence is None:
        return f"{role}: there is no evidence called {citation.evidence_id}"
    if evidence.status not in (Status.DATA, Status.EMPTY):
        return f"{role}: {evidence.id} is {evidence.status}, so it can't support a claim"

    quote = _plain(citation.quote)
    if len(quote.replace(diagnosis.name, "").strip()) < SHORTEST_QUOTE:
        return f"{role}: the quote is too short to mean anything"
    seen = _seen(ledger, case_id, evidence.id, evidence.output)
    if not any(quote in _plain(part) for part in seen):
        return f"{role}: the quote isn't in the part of {evidence.id} you were shown"

    if role == "state":
        if evidence.kind != "state":
            return f"state: {evidence.id} is a {evidence.kind} result, not a reading of state"
        lines = [line for part in seen for line in part.splitlines() if quote in _plain(line)]
        about = _names(diagnosis.name, [*map(str, evidence.arguments.values()), *lines])
        if not about and not _used_by(ledger, case_id, evidence, diagnosis.name):
            return f"state: {evidence.id} doesn't say that this is about {diagnosis.name}"
    return ""


def quote_check(ledger: Ledger, case_id: str, diagnosis: Diagnosis) -> str:
    """What is wrong with the evidence for a diagnosis, or an empty string.

    Passing means the quotes are real and one of them reads the component's state. It doesn't mean
    they support the cause.
    """
    problems = [
        _problem(ledger, case_id, diagnosis, role)
        for role in ("symptom", "state")
        if getattr(diagnosis, role)
    ]
    if diagnosis.symptom and diagnosis.symptom == diagnosis.state:
        problems.append("symptom and state are the same quote")
    return "; ".join(problem for problem in problems if problem)
