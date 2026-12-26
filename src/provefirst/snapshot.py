"""Decide what a Cloud-OpsBench tool result means.

The benchmark answers from recorded output. When a query wasn't recorded, most tools give the same
text as a real negative answer, so the text alone can't be trusted. Every kube-system pod, for
example, is in the recorded pod list but is "not found" when asked for by name.
"""

import json
import re
from pathlib import Path

from provefirst.ledger import Status

NEGATIVE = re.compile(r"No resources found|No [a-z]+ found\.$|Error from server \(NotFound\)")
# The benchmark's tools, and what a quote from each can support.
KINDS = {
    "GetResources": "state",
    "DescribeResource": "state",
    "GetAppYAML": "state",
    "GetClusterConfiguration": "state",
    "CheckServiceConnectivity": "state",
    "CheckNodeServiceStatus": "state",
    "GetServiceDependencies": "text",
    "GetErrorLogs": "text",
    "GetRecentLogs": "text",
    "GetAlerts": "metric",
}
FORMATS = ("show_labels", "output_wide", "output_yaml")


def _format(arguments: dict) -> str:
    return next((name for name in FORMATS if arguments.get(name)), "")


class Snapshot:
    def __init__(self, cache: dict, logs: dict):
        self.logs = logs
        # (resource type, namespace) -> format -> recorded listing. Cluster resources use "".
        self.listings: dict[tuple[str, str], dict[str, str]] = {}
        for key, output in cache.items():
            tool, _, arguments = key.partition(":")
            if tool != "GetResources":
                continue
            query = json.loads(arguments)
            if not query.get("name") and not query.get("label_selector"):
                scope = (query["resource_type"], query.get("namespace") or "")
                self.listings.setdefault(scope, {})[_format(query)] = output

    @classmethod
    def load(cls, case: Path) -> "Snapshot":
        cache = json.loads((case / "tool_cache.json").read_text())
        return cls(cache, json.loads((case / "raw_data/logs.json").read_text()))

    def status(self, arguments: dict, text: str, failed: bool) -> Status:
        text = text.strip()
        if failed or text.startswith("An unexpected error occurred"):
            return Status.ERROR
        if text.startswith("Error:"):
            missing = re.search("not recorded|not available|not found in records", text)
            return Status.NOT_RECORDED if missing else Status.ERROR
        # A recorded connection failure comes with a test report. The bare text means no record.
        if text in ("", "Connection failed"):
            return Status.NOT_RECORDED
        if text.startswith("No recent logs found"):
            recorded = arguments["service_name"] in self.logs
        elif NEGATIVE.match(text):
            recorded = self._shows_absence(arguments)
        else:
            # These two tools report an error when they have no record, so "none" is an answer.
            none = text.startswith(("No error logs found", "No active metric anomalies"))
            return Status.EMPTY if none else Status.DATA
        return Status.EMPTY if recorded else Status.NOT_RECORDED

    def _shows_absence(self, arguments: dict) -> bool:
        listings = self._listings_for(arguments["resource_type"], arguments.get("namespace") or "")
        name = arguments.get("name")
        if not name:
            return _format(arguments) in listings
        listing = listings.get("")
        if listing is None:
            return False
        header, *rows = listing.splitlines() or ["NAME"]
        return header.startswith("NAME") and name not in {
            row.split()[0] for row in rows if row.strip()
        }

    def _listings_for(self, resource: str, namespace: str) -> dict[str, str]:
        resource = resource.lower()
        for plural in (resource, resource + "s", resource + "es"):
            for scope in ((plural, namespace), (plural, "")):
                if scope in self.listings:
                    return self.listings[scope]
        return {}
