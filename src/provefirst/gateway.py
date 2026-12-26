"""The agent's only way to read a system. Every result is stored before the agent sees it."""

from collections.abc import Callable
from dataclasses import dataclass

from mcp import Client

from provefirst.ledger import Evidence, Ledger, Status

EXCERPT = 6000


@dataclass(frozen=True)
class System:
    """Something the agent can look into, and how to read its answers."""

    client: Client
    # Only these tools can be called. The kind says what a quote from the result can support.
    kinds: dict[str, str]
    # What a result means, from the arguments, the text and whether the call failed.
    status: Callable[[dict, str, bool], Status]
    live: bool


class Gateway:
    def __init__(self, system: System, ledger: Ledger, case_id: str):
        self.system = system
        self.ledger = ledger
        self.case_id = case_id

    async def call(self, tool: str, arguments: dict) -> str:
        if tool not in self.system.kinds:
            return f"Unknown tool {tool}. Available: {', '.join(self.system.kinds)}."
        evidence = await self.collect(tool, arguments)
        if evidence.status is Status.NOT_RECORDED:
            return (
                f"{evidence.id} [not recorded] Nobody captured this query, so it says nothing "
                "about the system. Try a broader query or another tool."
            )
        return self._show(evidence, 0)

    async def collect(self, tool: str, arguments: dict) -> Evidence:
        """Run a query and store the result, without showing it to the agent."""
        # A recorded case never changes, so repeating a query can't give new evidence.
        evidence = None
        if not self.system.live:
            evidence = self.ledger.same_call(self.case_id, tool, arguments)
        if evidence is None:
            result = await self.system.client.call_tool(tool, arguments)
            text = "\n".join(part.text for part in result.content if part.type == "text")
            status = self.system.status(arguments, text, bool(result.is_error))
            events = str(arguments.get("resource_type", "")).lower().startswith("event")
            kind = "text" if events else self.system.kinds[tool]
            evidence = self.ledger.add_evidence(self.case_id, tool, arguments, status, kind, text)
        return evidence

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
