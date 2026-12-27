# ProveFirst

ProveFirst is an on-call agent that can't change anything until code has checked the evidence for its
diagnosis.

Language models are good at naming a plausible cause for an incident and less good at confirming it. In the
[Cloud-OpsBench results](https://arxiv.org/abs/2603.00468), GPT-5 gave the right cause without collecting the
evidence to confirm it in 29.4% of cases on one system. That is tolerable in a suggestion. It is a problem if
the same agent can also restart a service or roll back its configuration.

This project asks one question: if an agent has to back its diagnosis with evidence that code can check, does
it decline when it is wrong more often than when it is right?

It is meant for an engineer paged for a service they didn't write. The limits apply to the agent only. A
person can roll back or restart at any time, and during a serious outage
[should do that before looking for a cause](https://sre.google/sre-book/effective-troubleshooting/).

## How it works

All five are built. Step 3 is the weakest: it let three of seven wrong diagnoses through in its first trial.

1. An agent investigates through read-only tools. Every result is stored with an ID.
2. Its diagnosis names a component and a cause, and quotes stored results. Code checks the quotes.
3. A separate model call, which doesn't see the agent's reasoning, writes a test that could show the diagnosis
   is wrong. Code runs the test and compares the result.
4. Code also checks that the blamed setting changed, and that requests didn't keep succeeding after it did. If all of
   this passes and the cause has a listed fix, the agent may propose it. A person approves it.
5. If anything is missing, the case goes to a person with what was confirmed, what was ruled out, and the best
   guess marked as unconfirmed.

It is written in Python with LangGraph, uses Gemini 3.5 Flash-Lite, and talks to its tools over MCP. The demo shop
it will repair reports metrics through OpenTelemetry.

## Status

The agent investigates recorded incidents, has its quotes checked, and closes each case with a diagnosis or a
hand-over note. A case that is killed part-way resumes without repeating finished work;
[tests](tests/test_graph.py) kill it at seven points. The
[demo shop](docs/architecture.md#demo-shop) runs and can be broken on purpose.

A separate action server can restore the shop's last good configuration once a person has approved it. In
[tests](docs/evaluation.md#crash-tests) that kill it at six points during a fix, no retry applied the fix twice.

In a [first trial](docs/evaluation.md#first-trial) on the shop, the agent diagnosed four bad configurations and a slow
outside provider correctly, one run each. The four proposed fixes worked and the provider went to a person. These
were easy cases: a script that restores whatever changed does as well.

On [three harder situations](docs/evaluation.md#provefirst-on-the-harder-situations), run three times each, it
restored only the faulty service in two of them, where the script also undid a harmless change. In the third it failed
every time. A provider was slow, checkout had just had a harmless change, and the agent blamed the change even though
it had read that calls to the provider were timing out. The quote check and the gate don't catch that.

The disproof test, step 3, was added for this and tried on
[five situations it wasn't developed on](docs/evaluation.md#the-disproof-test), three runs each. It stopped four of
seven wrong diagnoses and one of six right ones. The other three wrong ones led to a needless restore. The script made
one in all five situations.

Code now also asks [whether orders kept succeeding after the blamed
change](docs/evaluation.md#did-it-work-after-the-change). Asked about every changed setting in 19 situations, it
kept 10 of 12 real causes and cleared 7 of 12 harmless changes. It is wrong when a bad change takes a while to
show, and when the fault follows a harmless change within seconds. The agent hasn't been run with it yet. With this
check the script would get 13 of the 19 situations right instead of 8, so the agent has to beat that.

On the 40 [development cases](evals/split.json):

| | Answered right | Answered wrong | Handed over |
| --- | ---: | ---: | ---: |
| [Benchmark's own agent](evals/baseline.py) | 27 | 13 | 0 |
| The same agent, allowed to say it has no evidence | 27 | 13 | 0 |
| ProveFirst, first run | 25 | 1 | 14 |
| ProveFirst, second run | 26 | 2 | 12 |

Asking a model whether it has evidence did nothing: it said yes in all 40 cases, including the 13 it got wrong.
ProveFirst has to quote a reading of the faulty component's own state, and it leaves that blank in most of the
cases it gets wrong.

The code that checks the quotes has not earned its place yet. In two runs it changed the outcome of three cases,
and all three diagnoses were right. [The results](docs/evaluation.md#development-results) go through this. The
final cases haven't been run.

Two findings have already changed the evaluation. Before building an agent I checked how far fixed rules get on
the benchmark: a [100-line script](evals/rules.py) with no model diagnoses
[175 of 204 cases](results/rules.txt) correctly. A high score on this benchmark is therefore weak evidence of a
good agent, and the evaluation is built around a different measure. [Evaluation](docs/evaluation.md) explains it.

The trial showed that the benchmark's agent, as shipped, wasn't a fair opponent. It asks for tool calls written
as plain text, and 66 of 84 replies from this model were rejected for their format. With the same tools offered
as function calls, none were.

Next, in order: running the agent with that check, restarting a service, the final benchmark run, then the live
comparison.

## Try it on a recorded incident

You need [uv](https://docs.astral.sh/uv/) and a Google Cloud project with billing and the Vertex AI API enabled.
This case cost about one cent.

```bash
git clone --filter=blob:none --no-checkout https://github.com/LLM4Ops/Cloud-OpsBench bench
git -C bench sparse-checkout set --no-cone /agents/ /cloudopsbench_mcp/ /process-label/trainticket/ \
  /benchmark/trainticket/startup/1/ /benchmark/trainticket/runtime/40/
git -C bench checkout a38ef39616e1d1dfaa497948eb140ce5d58223cc
gcloud auth application-default login
uv run evals/agent.py startup/1 --max-cost 0.10
cat runs/agent/run-1/startup/1/note.txt
```

## Documentation

- [Architecture](docs/architecture.md)
- [Evaluation](docs/evaluation.md)
- [Decisions](docs/decisions.md), including related work and options turned down

## Credits

Recorded incidents, their tool server, the baseline agent and the diagnosis scorer come from
[Cloud-OpsBench](https://github.com/LLM4Ops/Cloud-OpsBench) (Wang et al., MIT licence). The incidents were
recorded on [TrainTicket](https://github.com/FudanSELab/train-ticket) (Apache 2.0).

ProveFirst is released under the [MIT licence](LICENSE).
