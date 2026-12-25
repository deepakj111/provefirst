"""Summarise the development runs of both agents. Makes no model calls.

Usage: uv run evals/compare.py > results/development.txt
"""

import json
import random
from collections import Counter
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import rules

from provefirst.checks import Diagnosis
from provefirst.ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Outcome:
    cause: str
    right: bool
    answered: bool
    cost: float
    first_refused: bool = False
    diagnosed: bool = True


def truth(case: str) -> tuple[str, str]:
    label = ROOT / "bench/process-label/trainticket" / case / "milestone.json"
    result = json.loads(label.read_text())["result"]
    return result["fault_object"], result["root_cause"]


def baseline(case: str, runs: str) -> Outcome:
    folder = ROOT / "runs" / runs / case
    answer = json.loads((folder / f"{folder.name}.json").read_text())["final_answer"]
    calls = json.loads((folder / "calls.json").read_text())
    submitted = json.loads(answer) if answer else {"top_3_predictions": [{}]}
    first = submitted["top_3_predictions"][0]
    answered = bool(answer) and submitted.get("evidence_found", True)
    right = (first.get("fault_object"), first.get("root_cause")) == truth(case)
    return Outcome(truth(case)[1], right, answered, sum(call["cost"] for call in calls))


def rules_script(case: str) -> Outcome:
    folder = ROOT / "bench/benchmark/trainticket" / case
    symptom = json.loads((folder / "metadata.json").read_text())["query"]
    app, cause = rules.diagnose(json.loads((folder / "tool_cache.json").read_text()), symptom)
    return Outcome(truth(case)[1], (f"app/{app}", cause) == truth(case), True, 0)


def before_check(case: str, run: int) -> Outcome:
    """What the first submission would have been worth if its quotes were taken on trust."""
    ledger = Ledger(ROOT / f"runs/agent/run-{run}" / case / "ledger.db")
    if not ledger.diagnoses(case):
        return Outcome(truth(case)[1], False, False, 0, diagnosed=False)
    _, text, problem = ledger.diagnoses(case)[0]
    guess = Diagnosis.model_validate_json(text)
    right = (guess.component, guess.cause) == truth(case)
    answered = guess.symptom is not None and guess.state is not None
    return Outcome(truth(case)[1], right, answered, 0, first_refused=bool(problem))


def provefirst(case: str, run: int) -> Outcome:
    folder = ROOT / f"runs/agent/run-{run}" / case
    ledger = Ledger(folder / "ledger.db")
    submitted = ledger.diagnoses(case)
    guess = Diagnosis.model_validate_json(submitted[-1][1]) if submitted else None
    right = guess is not None and (guess.component, guess.cause) == truth(case)
    spans = [json.loads(line) for line in (folder / "spans.jsonl").read_text().splitlines()]
    return Outcome(
        cause=truth(case)[1],
        right=right,
        answered=ledger.closed(case)[0] == "diagnosed",
        diagnosed=bool(submitted),
        cost=sum(span["attributes"].get("provefirst.cost", 0) for span in spans),
    )


def separation(outcomes: list[Outcome]) -> float | None:
    """Hand-over rate when the best guess is wrong, minus the rate when it is right."""
    rates = []
    for right in (False, True):
        group = [not o.answered for o in outcomes if o.right is right]
        if not group:
            return None
        rates.append(sum(group) / len(group))
    return rates[0] - rates[1]


def interval(outcomes: list[Outcome]) -> tuple[float, float]:
    """95% bootstrap interval for the separation, resampling cases."""
    rng = random.Random(0)
    samples = (separation(rng.choices(outcomes, k=len(outcomes))) for _ in range(5000))
    values = sorted(value for value in samples if value is not None)
    return values[int(0.025 * len(values))], values[int(0.975 * len(values))]


def show(name: str, outcomes: list[Outcome]) -> None:
    count = Counter((o.right, o.answered) for o in outcomes)
    right, wrong = count[True, True], count[False, True]
    print(f"\n{name}")
    print(f"  best guess right          {right + count[True, False]}")
    print(f"  answered                  {right} right, {wrong} wrong")
    print(f"  handed over               {count[True, False]} right, {count[False, False]} wrong")
    nets = ", ".join(f"{right - loss * wrong} (L={loss})" for loss in (0, 1, 3))
    print(f"  right minus L x wrong     {nets}")
    if right + wrong < len(outcomes):
        low, high = interval(outcomes)
        print(f"  gate separation           {separation(outcomes):.2f} ({low:.2f} to {high:.2f})")
    guessed = [o for o in outcomes if o.diagnosed]
    if len(guessed) < len(outcomes):
        low, high = interval(guessed)
        print(f"  without the {len(outcomes) - len(guessed)} that ended with no diagnosis")
        print(f"  gate separation           {separation(guessed):.2f} ({low:.2f} to {high:.2f})")


def main() -> None:
    cases = json.loads((ROOT / "evals/split.json").read_text())["development"]
    runs = {
        "Rules script": rules_script,
        "Baseline": partial(baseline, runs="baseline/run-1"),
        "Control: baseline that may decline": partial(baseline, runs="baseline-may-decline/run-1"),
        "ProveFirst run 1, quotes taken on trust": partial(before_check, run=1),
        "ProveFirst run 1, after the quote check": partial(provefirst, run=1),
        "ProveFirst run 2, quotes taken on trust": partial(before_check, run=2),
        "ProveFirst run 2, after the quote check": partial(provefirst, run=2),
    }
    outcomes = {name: [read(case) for case in cases] for name, read in runs.items()}
    print(f"{len(cases)} development cases. Intervals are 95%, from a bootstrap over cases.")
    print("In run 2 the quote check accepts a secret that the component's own configuration names.")
    for name, results in outcomes.items():
        show(name, results)

    print("\nBy fault: right best guesses, and answers given, for each system in the order above")
    for cause in sorted({o.cause for o in results}):
        groups = [[o for o in each if o.cause == cause] for each in outcomes.values()]
        cells = "".join(
            f"{sum(o.right for o in g):6}{sum(o.answered for o in g):3}" for g in groups
        )
        print(f"{cause:28}{cells}   of {len(groups[0])}")

    print()
    for name, results in outcomes.items():
        if refused := [o.right for o in results if o.first_refused]:
            print(f"{name}: refused {len(refused)} first submissions, {sum(refused)} right")
        if cost := sum(o.cost for o in results):
            print(f"{name}: ${cost:.2f}")


if __name__ == "__main__":
    main()
