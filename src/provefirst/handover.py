"""The note a person gets when a case closes, built from ledger rows."""

from provefirst.checks import Diagnosis
from provefirst.gate import SINCE_CHANGE
from provefirst.ledger import Ledger, Status


def write_note(ledger: Ledger, case_id: str, result: str, reason: str) -> str:
    lines = [ledger.symptom(case_id), ""]
    submitted = ledger.diagnoses(case_id)
    if submitted:
        _, text, problem = submitted[-1]
        diagnosis = Diagnosis.model_validate_json(text)
        found = "Diagnosis" if result in ("diagnosed", "proposed") else "Best guess, not confirmed"
        lines.append(f"{found}: {diagnosis.component}, {diagnosis.cause}")
        for role in ("symptom", "state"):
            citation = getattr(diagnosis, role)
            if citation is None:
                lines.append(f"  {role}: none found")
            else:
                lines.append(f"  {role} ({citation.evidence_id}): {citation.quote}")
        if problem:
            lines.append(f"  Problem with the evidence: {problem}")
    else:
        lines.append("No diagnosis was reached.")
    evidence = ledger.all_evidence(case_id)
    lines += [item.output for item in evidence if item.tool == SINCE_CHANGE and item.output]
    for attempt in (1, 2):
        if tested := ledger.test_result(case_id, attempt):
            lines.append(f"Test {attempt}: {tested[0]}, {tested[1]}")
    lines.append(f"{'Proposed' if result == 'proposed' else f'Closed as {result}'}: {reason}")

    for heading, statuses in (
        ("Looked at", (Status.DATA, Status.EMPTY)),
        ("Couldn't be checked", (Status.NOT_RECORDED, Status.ERROR)),
    ):
        lines += ["", heading]
        found = [item for item in evidence if item.status in statuses]
        for item in found:
            arguments = ", ".join(str(value) for value in item.arguments.values())
            lines.append(f"  {item.id} {item.tool}({arguments}): {item.status}")
        if not found:
            lines.append("  nothing")
    return "\n".join(lines)
