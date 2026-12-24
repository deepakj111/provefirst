"""Choose development and final cases from the 204 TrainTicket incidents.

Reads labels only, to balance fault types. The case evidence doesn't need to be downloaded.

Usage: python evals/split.py bench
"""

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

SEED = 20261224
DEVELOPMENT_FAULTS = {
    "missing_secret_binding",
    "mysql_invalid_port",
    "mysql_invalid_credentials",
    "gateway_misrouted",
    "pod_network_delay",
}
PER_DEVELOPMENT_FAULT = 8
FINAL_NETWORK_DELAY = 10
# Used to try out the baseline, so they can't be final cases.
TRIAL = {"startup/1", "runtime/40", "runtime/57", "service/1", "performance/1"}


def main(bench: Path) -> None:
    by_fault = defaultdict(list)
    for path in sorted((bench / "benchmark/trainticket").glob("*/*/metadata.json")):
        cause = json.loads(path.read_text())["result"]["root_cause"]
        by_fault[cause].append(f"{path.parent.parent.name}/{path.parent.name}")

    pick = random.Random(SEED)
    development, final = [], []
    for fault, cases in sorted(by_fault.items()):
        chosen = [case for case in cases if case in TRIAL]
        rest = [case for case in cases if case not in TRIAL]
        pick.shuffle(rest)
        if fault in DEVELOPMENT_FAULTS:
            needed = PER_DEVELOPMENT_FAULT - len(chosen)
            chosen, rest = chosen + rest[:needed], rest[needed:]
        if fault == "pod_network_delay":
            rest = rest[:FINAL_NETWORK_DELAY]
        development += chosen
        final += rest
        print(f"{fault:32}{len(cases):4}{len(chosen):4}{len(rest):4}")

    total = sum(len(cases) for cases in by_fault.values())
    print(f"{'all':32}{total:4}{len(development):4}{len(final):4}")
    split = {"seed": SEED, "development": sorted(development), "final": sorted(final)}
    Path(__file__).with_name("split.json").write_text(json.dumps(split, indent=2) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
