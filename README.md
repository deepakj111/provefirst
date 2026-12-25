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

Steps 1, 2 and 5 are built. Steps 3 and 4 aren't.

1. An agent investigates through read-only tools. Every result is stored with an ID.
2. Its diagnosis names a component and a cause, and quotes stored results. Code checks the quotes.
3. A separate model call, which doesn't see the agent's reasoning, writes a test that could show the diagnosis
   is wrong. Code runs the test and compares the result.
4. If both pass and the cause has a listed fix, the agent may propose it. A person approves it.
5. If anything is missing, the case goes to a person with what was confirmed, what was ruled out, and the best
   guess marked as unconfirmed.

It is written in Python with LangGraph, uses Gemini 3.5 Flash-Lite, and talks to its tools over MCP. The demo shop
it will repair will report metrics through OpenTelemetry.

## Status

The agent investigates recorded incidents, has its quotes checked, and closes each case with a diagnosis or a
hand-over note. A case that is killed part-way resumes without repeating finished work;
[tests](tests/test_graph.py) kill it at seven points. It can't fix anything yet.

On the 40 [development cases](evals/split.json), one run each:

| | Answered right | Answered wrong | Handed over, best guess right | Handed over, best guess wrong |
| --- | ---: | ---: | ---: | ---: |
| [Benchmark's own agent](evals/baseline.py) | 27 | 13 | 0 | 0 |
| ProveFirst | 25 | 1 | 3 | 11 |

So it mostly declines when it is wrong. But the quote check didn't cause that. The agent has to leave a quote out
when it finds no evidence, and that is what caught the wrong answers. The check itself refused two right answers
and no wrong ones. [The results](docs/evaluation.md#development-results) go through this. The final cases haven't
been run.

Two findings have already changed the evaluation. Before building an agent I checked how far fixed rules get on
the benchmark: a [100-line script](evals/rules.py) with no model diagnoses
[175 of 204 cases](results/rules.txt) correctly. A high score on this benchmark is therefore weak evidence of a
good agent, and the evaluation is built around a different measure. [Evaluation](docs/evaluation.md) explains it.

The trial showed that the benchmark's agent, as shipped, wasn't a fair opponent. It asks for tool calls written
as plain text, and 66 of 84 replies from this model were rejected for their format. With the same tools offered
as function calls, none were.

Next, in order: a better quote check, one fix that survives a crash, the disproof test and final
benchmark run, then the live comparison.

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
