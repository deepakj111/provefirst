"""One attempt to show that a diagnosis is wrong. A model writes the test and code decides it."""

import asyncio
import json
import operator
import re
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from provefirst.checks import Diagnosis
from provefirst.gateway import Gateway
from provefirst.ledger import Evidence, Ledger, Status
from provefirst.model import Model

PROMPT = Path(__file__).with_name("skeptic.md").read_text()
# How much of a cited result to show on each side of the quote, and of each other result.
AROUND = 2000
OTHERS = 1500


class Expected(BaseModel):
    text: str = Field(min_length=3, description="Short text that will be on a line of the result")
    number: str = Field(
        default="",
        pattern=r"^([<>=] ?\d+(\.\d+)?)?$",
        description='Condition on the number right after the text, such as "> 20" or "= 0". '
        "Leave empty if the text alone is enough.",
    )

    def found(self, output: str) -> bool:
        """Whether a line has the text, followed by a number that fits if there is a condition."""
        rest = re.findall(re.escape(self.text) + r"(.*)", output, re.IGNORECASE)
        if not self.number:
            return bool(rest)
        numbers = [float(n.group()) for r in rest if (n := re.search(r"\d+(\.\d+)?", r))]
        fits = {">": operator.gt, "<": operator.lt, "=": operator.eq}[self.number[0]]
        return any(fits(n, float(self.number[1:])) for n in numbers)


class Disproof(BaseModel):
    rival: str = Field(description="The likeliest other explanation, as component and cause")
    tool: str = Field(description="The query to run")
    arguments: str = Field(description='Its arguments as a JSON object, such as {"name": "x"}')
    if_right: Expected = Field(description="What the result shows if the diagnosis is right")
    if_rival: Expected = Field(description="What it shows if the other explanation is right")


SUBMIT = {
    "type": "function",
    "function": {
        "name": "submit_test",
        "description": "Give your test.",
        "parameters": Disproof.model_json_schema(),
    },
}


def verdict(test: Disproof, evidence: Evidence) -> tuple[str, str]:
    if evidence.status not in (Status.DATA, Status.EMPTY):
        return "not_tested", f"the result was {evidence.status}"
    right, rival = test.if_right.found(evidence.output), test.if_rival.found(evidence.output)
    if right == rival:
        return "not_tested", f"the result fits {'both' if right else 'neither'}"
    if rival:
        return "disproved", f"{evidence.id} fits another explanation: {test.rival}"
    return "survived", f"{evidence.id} fits the diagnosis and not the other explanation"


def _cited(ledger: Ledger, case_id: str, diagnosis: Diagnosis) -> list[tuple[Evidence, str]]:
    citations = (diagnosis.symptom, diagnosis.state)
    return [(ledger.evidence(case_id, c.evidence_id), c.quote) for c in citations]


def _prompt(
    ledger: Ledger, case_id: str, diagnosis: Diagnosis, about: dict[str, str], tools: list[dict]
) -> str:
    parts, cited = [], _cited(ledger, case_id, diagnosis)
    for evidence, quote in cited:
        at = max(evidence.output.find(quote.strip()), 0)
        excerpt = evidence.output[max(0, at - AROUND) : at + len(quote) + AROUND]
        query = f"{evidence.tool}({json.dumps(evidence.arguments)})"
        parts.append(f'"{quote}" from {query}:\n\n{excerpt}')
    # Results of earlier tests were never shown to the agent, so they are left out here too.
    others = [
        f"{e.tool}({json.dumps(e.arguments)}):\n\n{e.output[:OTHERS]}"
        for e in ledger.all_evidence(case_id)
        if e not in [c for c, _ in cited] and ledger.shown(case_id, e.id)
    ]
    return PROMPT.format(
        symptom=ledger.symptom(case_id),
        component=diagnosis.component,
        cause=diagnosis.cause,
        evidence="\n\n".join(parts),
        others="\n\n".join(others) or "Nothing.",
        tools="\n".join(json.dumps(tool["function"]) for tool in tools),
        **about,
    )


def _problem(
    ledger: Ledger, case_id: str, diagnosis: Diagnosis, gateway: Gateway, text: str
) -> str:
    """Why a test can't be run, or an empty string."""
    try:
        test = Disproof.model_validate_json(text)
        arguments = json.loads(test.arguments)
    except ValidationError as error:
        problems = (f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
        return f"the test is malformed ({'; '.join(problems)})"
    except json.JSONDecodeError:
        return "the arguments aren't JSON"
    if test.tool not in gateway.system.kinds or not isinstance(arguments, dict):
        return "the query must be one of those listed, with a JSON object as arguments"
    if test.if_right == test.if_rival:
        return "both explanations expect the same"
    for evidence, _ in _cited(ledger, case_id, diagnosis):
        if (test.tool, arguments) == (evidence.tool, evidence.arguments):
            return f"{evidence.id} already holds the result of that query"
    return ""


async def disprove(
    gateway: Gateway, ledger: Ledger, model: Model, about: dict[str, str], tools: list[dict]
) -> tuple[str, str]:
    """Test the accepted diagnosis: survived, disproved or not_tested, and why.

    A test that can't be used may be replaced once. What was expected is stored before the query is
    run, and the model isn't shown the result.
    """
    case_id = gateway.case_id
    diagnosis = Diagnosis.model_validate_json(ledger.diagnoses(case_id)[-1][1])
    messages = [{"role": "user", "content": _prompt(ledger, case_id, diagnosis, about, tools)}]
    choice = {"type": "function", "function": {"name": "submit_test"}}
    for attempt in (1, 2):
        # After a crash the stored rows are used, so nothing is paid for or decided twice.
        text = ledger.test(case_id, attempt)
        if text is None:
            reply = await asyncio.to_thread(
                model.call, messages, tools=[SUBMIT], tool_choice=choice
            )
            calls = reply.get("tool_calls")
            text = ledger.add_test(
                case_id, attempt, calls[0]["function"]["arguments"] if calls else ""
            )
        result = ledger.test_result(case_id, attempt)
        if result is None:
            problem = _problem(ledger, case_id, diagnosis, gateway, text)
            if problem:
                result = ("not_tested", problem)
            else:
                test = Disproof.model_validate_json(text)
                result = verdict(test, await gateway.collect(test.tool, json.loads(test.arguments)))
            ledger.add_test_result(case_id, attempt, *result)
        if result[0] != "not_tested":
            return result
        again = f"That test couldn't be used: {result[1]}. Write a different one.\n\n{text}"
        messages = [*messages, {"role": "user", "content": again}]
    return result
