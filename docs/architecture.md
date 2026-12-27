# Architecture

This is the intended design. The [README](../README.md) says what exists.

The model chooses what to look at and what it thinks is wrong. It has no write access. Checking evidence,
granting permission and changing the system are ordinary code.

```mermaid
flowchart TD
    alert[Alert] --> inv[Investigator]
    inv <-->|read-only calls| gw[Evidence gateway]
    gw <--> src[Benchmark or shop telemetry]
    gw --> ledger[(Ledger)]
    inv -->|diagnosis| quote[Quote check]
    quote --> skep[Skeptic writes a test]
    skep --> run[Code runs the test]
    run --> gate[Gate]
    gate --> person{Approval}
    person -->|signed action ID| act[Action server]
    act --> shop[Demo shop]
    shop --> watch[Recovery watcher]
    watch -->|undo if worse| act
    quote & run & gate --> hand[Hand-over note]
```

Two boxes use a language model: the investigator, which runs a tool loop, and the skeptic, which is a single
call, repeated once if its test can't be used. Recorded incidents stop at the gate because there is nothing to fix.

LangGraph runs the steps from the investigator to the approval and saves progress after each one, so a case can
wait for a person or survive a restart. The ledger holds the facts: evidence, approvals and what was changed.

## Evidence gateway

All tool calls go through one module. It validates arguments, stores the full output under an ID such as `E4`,
and returns the ID with an excerpt. An ordinary event listing in the benchmark can run to several hundred
thousand characters, so the agent asks for more, or searches the stored text, only when it needs to. The ledger
records which parts it was shown.

Each result has a status:

| Status | Meaning | Can support a claim |
| --- | --- | --- |
| data | The source returned something | yes |
| empty | The query ran over a known scope and matched nothing | yes |
| not recorded | The source can't say | no |
| error | The call failed | no |

The third one exists because recorded incidents can't answer every question. The benchmark's tools return "No
resources found" both when something is absent and when nobody recorded it. The gateway treats a negative
answer as real only if that resource type and namespace were captured. For a named object, the recorded listing
must also show that the name isn't there. The agent isn't shown the text of an unrecorded answer, only that
nobody captured it.

## Quote check

A diagnosis is structured data:

```json
{
  "component": "app/ts-assurance-service",
  "cause": "missing_secret_binding",
  "symptom": { "evidence_id": "E2", "quote": "CreateContainerConfigError" },
  "state": { "evidence_id": "E4", "quote": "secret \"ts-assurance-mysql\" not found" }
}
```

Both quotes must appear in stored output the agent was shown. One has to be a symptom. The other has to be a
direct reading of the named component's state or configuration, because the common failure in
[published traces](https://arxiv.org/abs/2603.00468) is stopping at a suggestive log line.

The agent has 20 calls, and the last one has to be a diagnosis. If a quote is refused it is told why and can
correct it once. If it found no evidence for one of the two, it says so and the case goes to a person.

The check stops invented evidence. It can't tell whether a genuine quote supports the conclusion. The benchmark
shows how that goes wrong: its event listings often contain real failures of other services. A pod's description
also includes its recent events, and the check doesn't tell those apart from its state.

## Disproof test

The skeptic sees the diagnosis, the quoted evidence and the start of every other result the agent was shown, but
not the agent's reasoning. It names a rival cause and one query, and states before the query runs what text would
appear under each. It may add a condition on the number after the text, such as more than 20 timeouts. Code stores
that, runs the query and compares.

Both explanations have to predict something that appears. If "this text is missing" were allowed, a wrong guess at a
log line's wording would pass as evidence. The query can't be one of the two that were quoted. It may repeat another
one, and on the shop it usually does, because the agent has read nearly everything there. So this is mostly a second
look at the evidence with a rival in mind, not a blind prediction.

| Result | Outcome |
| --- | --- |
| Only the text expected if the diagnosis is right | survived |
| Only the text expected if the rival is right | disproved |
| Both, neither, or no usable result | not tested, and one more try without being shown the result |

Only "survived" lets a fix go forward. The model can still choose a weak test, and in the
[first trial](evaluation.md#the-disproof-test) it often did.

## Demo shop

[The shop](../shop/compose.yaml) is what ProveFirst will repair: a checkout service, a payments service, a database
and a stand-in for an outside payment company, with 20 orders a second going through. It runs on one machine with
Docker Compose, and every start is a clean one.

Each service's port, release, pool size and database login are one versioned record, kept in a second database so
that a broken shop can still be repaired. A service watches its record and restarts its web server when the record
changes. A release selects code within one image, which is simpler than a real deployment.

The agent reads the shop through [three tools](../shop/tools.py): recent metrics, log lines, and the configuration
with what changed since it was last good. Passwords are hidden, and the tool says only whether one changed.
Readings of the shop are never reused, since it changes while the agent looks.

[Tests](../tests/test_shop.py) check that a bad release, port, pool size or password breaks checkout, and that the
earlier configuration fixes it.

## Fixes

| Action | Allowed when | Undo |
| --- | --- | --- |
| Restore configuration, including the release | The current version isn't the last known good one | Restore the replaced version |
| Restart a service | It is failing its own health check | None |

A table maps causes to actions, and the action's target must be the diagnosed component. Causes that aren't in
the table are handed over. Code picks the configuration version, not the model. The table also names the setting each
cause is about, and that setting must have changed since the configuration was last good. If the agent blames the
port and only the pool size changed, nothing is proposed.

Code then looks up when the setting got its present value and reads the shop's order counts from five seconds
later, for up to an hour. If 100 orders in a row succeeded, the change alone didn't cause the failure and the case
is handed over. A change that broke 3% of orders or more would pass that by luck less than one time in 20. Missing
or unreadable metrics also mean a hand-over, and so does a change made only seconds ago. A bad change that works at
first is cleared too, which costs a repair but doesn't cause a wrong one. This comes before the disproof test
because it is free.

On the shop the diagnosis must also survive the disproof test. Recorded incidents skip it until it has been
measured on the development cases.

Approval covers one exact action and its undo, and expires after ten minutes. Both are signed with a key that
the agent process doesn't have, so the agent can't approve its own proposal or alter an approved one. Approval
records who took responsibility. It shouldn't be relied on to catch a persuasive mistake.

## Crashes during a fix

The action server is a separate process with the only write credentials. It takes an action ID, reads the rest
from the ledger, and checks the signature, expiry and precondition again just before acting.

If it dies mid-fix, the outcome is unknown. It records that it has started, makes the change on condition that
the target is still in the approved state, and labels the change with the action ID. After a crash it looks for
that label. An action ends as done, not applied or refused. If the target can't be reached the answer is unknown,
no end is recorded, and the action can be tried again.

For configuration, the condition and the label are written in one database transaction. Restarts are harder.
Docker completes a restart even if the caller has gone away, so a retry could restart the service twice. The
action server instead removes the specific container that was approved and creates a labelled replacement. A
late duplicate then has nothing left to remove. This isn't built yet.

Attempts may repeat, but the effect of one action ID should happen at most once. One gap remains: a server that
pauses between its last check and the request can act just after the approval expires.

## Recovery

Each proposal includes a prediction, such as checkout errors falling below 2% within 90 seconds. The watcher
follows the service for two minutes. Recovery needs enough traffic to judge and a healthy final minute, and
missing metrics count as unknown.

The change is undone automatically only if things get worse. If nothing improves, a correct configuration stays
in place and the case is handed over, since a second fault may be hiding the effect. Recovering differently
from the prediction is recorded separately from recovering as predicted. Neither proves the cause was right.

## Telemetry

The shop's services send metrics to Prometheus through OpenTelemetry. The watcher needs measured error rates.
Services also time each outgoing call by destination and outcome, which separates a slow checkout service from a
slow outside provider. Calls that time out are counted, because the standard `httpx` instrumentation leaves them
out and a hung provider would look like one that was never called.

OpenTelemetry doesn't export a counter until something has touched it, so a service with no errors looks the
same as one that isn't reporting. Services therefore create their counters at zero, and a missing series counts
as not recorded. Prometheus also keeps returning a silent service's last value for up to five minutes, so the
watcher checks the age of each sample.

The agent emits a span for each model and tool call, with tokens, cost and duration. A process that is killed
loses the spans it had open, so spans are used for cost and debugging only. Decisions read the ledger.

## Trust boundaries

Log text, anything a shop customer can send, and all model output are untrusted. The operator, the host and the
code of the gate and action server are trusted.

| Threat | Control | What remains |
| --- | --- | --- |
| Log text gives the agent orders | No tool it holds can approve or change anything | A wasted case |
| Log text describes a believable false cause | State evidence required, precondition read again before acting | A wrong diagnosis, or an unnecessary but permitted fix |
| The agent forges an approval | Signature key held elsewhere, checked on every attempt | Someone with access to the host. A forged row can block a fix, not cause one |
| Secrets reach the model provider | The shop's configuration tool hides passwords | Secrets printed in logs |

The ledger is only appended to by the application. An administrator could still edit it. The action server
controls Docker, which is close to full control of its host, and that is acceptable only because the host is a
disposable demo. This version shouldn't be pointed at real company logs.

## Left out

There is no chat interface, long-term memory, shell access or automatic approval. Alert grouping, paging, code
changes and security incidents are out of scope. Known failures with a known fix are better handled by a script.
