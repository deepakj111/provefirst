# Decisions

Newest at the bottom. Reversed decisions stay, with a note on what changed.

## December 2026

### Code checks proof, not a second model

Asking another model whether a claim is supported is more flexible, but it can make the same mistake as the
first one. Matching a quote against stored output gives the same answer every time and can be tested. It only
shows that the evidence exists, not that it is relevant.

### Two agents at most

Each extra agent adds cost, delay and a hand-off where information gets lost. ProveFirst starts with one. The
skeptic stays only if it improves results on the development cases, and the comparison is published either
way.

### Separate servers for reading and writing

One server with instructions not to misuse the write tools would be simpler. Instructions can be ignored or
overridden by text in a log. A process without write credentials can't make the change at all.

### Three fixes and no shell

A shell would cover more incidents, but its effects can't be checked in advance or reliably undone. Many real
failures won't match any of the three fixes, and those are handed over.

### Recorded incidents before a live system

Recorded cases are cheap, repeatable and come with a published baseline. They can't show whether a fix works,
so the live shop comes second.

### LangGraph for the flow, plain MCP client for tools

A case has to pause for approval and resume later, possibly after a restart. LangGraph already does that. Its
MCP adapter doesn't fit, though: `langchain-mcp-adapters` 0.3.2 requires version 1 of the MCP SDK, and the
benchmark server requires version 2. Tools are called with the SDK's own client.

### Missing data is not evidence

The benchmark's connectivity tool answers "Connection failed" when asked about a port that was never
recorded. Taken literally, that looks like proof of a network fault. The gateway marks these answers as not
recorded, and claims can't cite them.
