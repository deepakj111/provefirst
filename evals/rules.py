"""Diagnose Cloud-OpsBench TrainTicket cases with fixed rules and no model.

The rules were written knowing the ten fault names and after reading five cases. The score shows how
far pattern matching goes on this benchmark. It says nothing about faults the rules don't name.

Usage: python evals/rules.py bench
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

NAMESPACE = "train-ticket"


def app_of(pod: str) -> str:
    return re.sub(r"-[a-z0-9]+-[a-z0-9]{5}$", "", pod)


def table(cache: dict, resource: str) -> list[list[str]]:
    args = {"resource_type": resource, "name": "", "namespace": NAMESPACE}
    text = cache.get("GetResources:" + json.dumps(args, separators=(",", ":")), "")
    return [line.split() for line in text.splitlines()[1:] if line.strip()]


def error_logs(cache: dict) -> dict[str, str]:
    logs = {}
    for key, value in cache.items():
        if key.startswith("GetErrorLogs:"):
            service = json.loads(key.split(":", 1)[1])["service_name"]
            logs[service] = json.dumps(value)
    return logs


def slowest_service(cache: dict) -> str:
    """Service with the largest relative rise in median latency, ignoring the two entry points."""
    worst, name = 0.0, ""
    for alert in cache["GetAlerts:{}"].get("alerts", []):
        service = alert.get("name", "")
        if not service.startswith("ts-") or service in ("ts-gateway-service", "ts-ui-dashboard"):
            continue
        for line in alert.get("evidence", []):
            rise = re.search(r"p50latency: .*\(\+([\d.]+)%", line)
            if rise and float(rise[1]) > worst:
                worst, name = float(rise[1]), service
    return name


def diagnose(cache: dict, symptom: str) -> tuple[str, str]:
    for row in table(cache, "deployments"):
        if row[1] == "0/0":
            return row[0], "deployment_zero_replicas"

    logs = error_logs(cache)
    for pod, ready, status, *_ in table(cache, "pods"):
        up, wanted = ready.split("/")
        if not pod.startswith("ts-") or (up == wanted and status == "Running"):
            continue
        app = app_of(pod)
        log = logs.get(app, "")
        if "CreateContainerConfig" in status:
            return app, "missing_secret_binding"
        if "Access denied" in log:
            return app, "mysql_invalid_credentials"
        if re.search("Communications link failure|Connection refused", log):
            return app, "mysql_invalid_port"
        if re.search("address (already )?in use|bind", log, re.IGNORECASE) or wanted == "2":
            return app, "service_sidecar_port_conflict"

    every_log = " ".join(logs.values())
    if "read-only" in every_log:
        return "tsdb-mysql", "db_readonly_mode"
    if "Too many connections" in every_log:
        return "tsdb-mysql", "db_connection_exhaustion"
    for key, value in cache.items():
        if key.startswith("GetAppYAML:") and re.search("dnsPolicy|dnsConfig|hostAliases", value):
            return json.loads(key.split(":", 1)[1])["app_name"], "service_dns_resolution_failure"
    if symptom == "Service quality degradation.":
        return slowest_service(cache), "pod_network_delay"
    return "ts-gateway-service", "gateway_misrouted"


def main(bench: Path) -> None:
    total, right = Counter(), Counter()
    for case in sorted((bench / "benchmark/trainticket").glob("*/*/metadata.json")):
        metadata = json.loads(case.read_text())
        cache = json.loads((case.parent / "tool_cache.json").read_text())
        answer = diagnose(cache, metadata["query"])
        truth = metadata["result"]
        cause = truth["root_cause"]
        total[cause] += 1
        right[cause] += answer == (truth["fault_object"].removeprefix("app/"), cause)

    for cause in sorted(total):
        print(f"{cause:32}{right[cause]:4} / {total[cause]}")
    print(f"{'all':32}{right.total():4} / {total.total()}  ({right.total() / total.total():.1%})")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
