"""The agent's only way to read a system. Every result is stored before the agent sees it."""

from mcp import Client

from provefirst.ledger import Evidence, Ledger, Status
from provefirst.snapshot import Snapshot

# Only these tools can be called. The kind says what a quote from the result can support.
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
EXCERPT = 6000


class Gateway:
    def __init__(self, client: Client, ledger: Ledger, case_id: str, snapshot: Snapshot):
        self.client = client
        self.ledger = ledger
        self.case_id = case_id
        self.snapshot = snapshot

    async def call(self, tool: str, arguments: dict) -> str:
        if tool not in KINDS:
            return f"Unknown tool {tool}. Available: {', '.join(KINDS)}."
        # A recorded case never changes, so repeating a query can't give new evidence.
        evidence = self.ledger.same_call(self.case_id, tool, arguments)
        if evidence is None:
            result = await self.client.call_tool(tool, arguments)
            text = "\n".join(part.text for part in result.content if part.type == "text")
            status = self.snapshot.status(arguments, text, bool(result.is_error))
            events = str(arguments.get("resource_type", "")).lower().startswith("event")
            kind = "text" if events else KINDS[tool]
            evidence = self.ledger.add_evidence(self.case_id, tool, arguments, status, kind, text)
        if evidence.status is Status.NOT_RECORDED:
            return (
                f"{evidence.id} [not recorded] Nobody captured this query, so it says nothing "
                "about the system. Try a broader query or another tool."
            )
        return self._show(evidence, 0)

    def read(self, evidence_id: str, offset: int = 0, find: str = "") -> str:
        """Show more of a stored result, from an offset or from the next match after it."""
        evidence = self.ledger.evidence(self.case_id, evidence_id)
        if evidence is None or evidence.status is Status.NOT_RECORDED:
            return f"There is no readable evidence called {evidence_id}."
        if offset > len(evidence.output):
            return f"{evidence_id} has only {len(evidence.output)} characters."
        if find:
            match = evidence.output.lower().find(find.lower(), offset)
            if match < 0:
                return f'"{find}" is not in {evidence_id} after character {offset}.'
            line = evidence.output.rfind("\n", 0, match) + 1
            offset = max(line, match - 200)
        return self._show(evidence, offset)

    def _show(self, evidence: Evidence, start: int) -> str:
        size = len(evidence.output)
        stop = min(size, start + EXCERPT)
        self.ledger.add_shown(self.case_id, evidence.id, start, stop)
        heading = f"{evidence.id} [{evidence.status}]"
        if stop - start < size:
            heading += f" characters {start} to {stop} of {size}"
        return f"{heading}\n{evidence.output[start:stop]}"
