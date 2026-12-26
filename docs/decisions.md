# Decisions

## December 2026

### Measure the gate, not the diagnosis

The first plan was to beat the benchmark's agent on accuracy. Two things changed that. A script with no model
gets 175 of 204 cases right, and a vendor listed in the benchmark's README reports 82.8% with a different
system. Another point of accuracy wouldn't mean much. Whether an agent can tell its good answers from its bad
ones is still open, and it decides whether the agent should be allowed to act.

### Evidence for the action, not proof of the cause

An earlier version said a cause must be proved before anything is fixed. Operations teams don't work like that,
and restarting a hung service never proves why it hung. In a
[study of 152 Microsoft Teams incidents](https://doi.org/10.1145/3542929.3563482), most were mitigated without
a code or configuration fix. The rule now covers only what the agent's own action depends on.

### Code checks quotes

A second model could judge whether evidence supports a claim, and would sometimes catch what a text match
can't. It would also be unpredictable: in [one study](https://arxiv.org/abs/2608.12571), models checking legal
citations caught 37 to 61% of wrong page references in court opinions. Text matching has a known blind spot, so
I use it for permission and measure the blind spot by hand. A judge model is
[tested against those hand labels](evaluation.md#can-a-model-judge-the-evidence), outside the gate.

### One agent and one skeptic call

Published results often favour the simpler agent, both on
[multi-hop questions at equal token budgets](https://arxiv.org/abs/2604.02460) and on
[root cause analysis](https://arxiv.org/abs/2610.35767). In the Cloud-OpsBench paper, adding a reflection step
moved one model's TrainTicket accuracy from 0.55 to 0.57 for 1.8 times the tokens. The skeptic is a single call
that has to produce new evidence. If it stops as many right answers as wrong ones, it goes.

### Missing data is not evidence

The benchmark's connectivity tool says "Connection failed" for any port that wasn't recorded. Its resource tool
says "No resources found" for namespaces nobody captured: in one case, deployments in `kube-system`, although
pods there are listed. Asking for one of those pods by name is worse. In the five cases I checked, every
`kube-system` pod is in the recorded list and every one is "not found" when queried directly, including the
cluster's DNS server. An agent looking into a DNS fault could quote that as proof.

Matching on the message text wasn't enough, so the gateway checks what the snapshot covers.

### LangGraph for progress, the ledger for facts

A case can wait a long time for approval, and an investigation makes many paid model calls before that.
LangGraph saves progress after each step, so a crash or a pause resumes from the last finished step without
paying for the earlier ones again.

It runs an interrupted step again from its start, which would be dangerous if that step had created an action.
So each step looks for its own ledger row before writing one, the ledger allows one fix per case, and the
approval step only reads. Whether something was approved or applied is always read from the ledger, never from
LangGraph's saved state. Applying a fix is outside the graph, in the action server.

A loop over the ledger would also work, with less to install. It would need its own way to save the
investigator's conversation.

### MCP where there is a process boundary

The shop's tools and the action server are separate processes and speak MCP. The tools have the shop's read login and
use Docker to read logs, and the action server has the only login that can change anything. The benchmark also
provides its tools as an MCP server, which runs inside the agent's process. The gateway runs there too, so it is a
normal module. Tools are called with the official SDK because `langchain-mcp-adapters` 0.3.2
needs version 1 and the benchmark server needs version 2.

### SQLite for the ledger, Postgres for the shop

A few processes on one machine write a few ledger rows per second at most, which SQLite handles without a
server. The reason to use a database server would be to stop the agent from writing approvals, and signing them
does that without one.

The shop needs Postgres because some of its failures are database failures, and SQLite has no passwords or
connection limits to get wrong. Its configuration is kept in a separate Postgres database, so a broken shop
password can't block the repair. A configuration change and the action ID that caused it are saved in one
transaction, using a login that only the action server has.

### One small model

The final benchmark is 810 runs with many model calls in each, so the model has to be cheap. Gemini 3.5
Flash-Lite lets me run every case three times, and I'd rather have repeated runs of a small model than one run
of a large one. In the [trial](../results/baseline-trial.txt), a baseline case cost between 1 and 19 cents.

The baseline uses the same model, so a difference between the systems doesn't come from the model. The results
will only describe this one. A stronger model might need the checks less, and that isn't tested here.

### OpenTelemetry, without a tracing server

The recovery check needs metrics, and the agent's own cost and timing can use the same format. Prometheus
accepts OpenTelemetry data directly, so there is no collector, and there are no dashboards because the agent is
the reader.

I considered Jaeger for tracing requests across services. The only question it would answer is whether checkout
or the payment provider is slow, and timing outgoing calls by destination answers that with one less server. A
larger system, where nobody knows in advance which call to time, would need the traces.

The naming rules for model calls were still marked as in development in mid-2026, so the version is pinned.

### Two fixes

Restoring configuration and restarting cover the failures in the demo. Changing a pool size was a third, but a
pool size is just another configuration value. A shell would handle more cases and couldn't be checked before
it runs.

## Related work

Agents that investigate, cite evidence and ask before acting already exist.
[HolmesGPT](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/kubernetes-remediation-mcp/) applies
Kubernetes fixes behind human approval. [kubesleuth](https://github.com/Suryanshu24052006/kubesleuth) checks in
code that quotes appear in tool output. [STRATUS](https://arxiv.org/abs/2506.02009) can undo its own changes.
["Idempotency Is Not Recovery"](https://arxiv.org/abs/2611.23353) uses a ledger and a check of the real state
to recover interrupted tool calls, which is the approach taken here.

This project puts those ideas in one small system to measure what the checks stop and what they cost.
