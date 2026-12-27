# Evaluation

Written before the agent. Changes are listed at the end with the reason.

## What is being tested

An agent that must back its diagnosis with checked evidence will decline some cases. That is useful only if it
declines the cases it would have got wrong. The main measure is therefore:

> hand-over rate when the best guess is wrong, minus hand-over rate when it is right

A gate that declines at random scores zero, however many cases it hands over. Accuracy is reported beside it.

## Recorded incidents

The data is the TrainTicket part of [Cloud-OpsBench](https://github.com/LLM4Ops/Cloud-OpsBench): 204 incidents
injected into a 41-service booking system on Kubernetes and stored as snapshots. An agent investigates through
ten read-only tools. It was chosen because it runs on a laptop, includes a baseline agent and scorer, and
labels the evidence for each case. Live benchmarks such as [SREGym](https://arxiv.org/abs/2605.07161) are more
realistic and need a cluster this project doesn't have.

Forty cases are for development. The final test uses 135: every remaining case except for pod network delay,
which would otherwise dominate, so ten are drawn. [Selection](../evals/split.py) uses a fixed seed and is
committed before the agent is written. The five cases used to try out the baseline are placed in development.

| Fault | Available | Development | Final |
| --- | ---: | ---: | ---: |
| Missing secret | 24 | 8 | 16 |
| Wrong MySQL port | 22 | 8 | 14 |
| Wrong MySQL credentials | 24 | 8 | 16 |
| Gateway misrouted | 19 | 8 | 11 |
| Pod network delay | 47 | 8 | 10 |
| Service DNS failure | 18 | 0 | 18 |
| Sidecar port conflict | 18 | 0 | 18 |
| Deployment scaled to zero | 17 | 0 | 17 |
| Database read-only | 10 | 0 | 10 |
| Database connections exhausted | 5 | 0 | 5 |
| Total | 204 | 40 | 135 |

The last five faults are not used in development and are reported separately.

### What this dataset can't show

- **Rules do well.** [evals/rules.py](../evals/rules.py) uses no model and gets
  [175 of 204](../results/rules.txt). It was written knowing the fault names and was run on every case, before
  the split existed. High accuracy here shows that an agent handles familiar faults. It doesn't show that an
  agent is needed for them.
- **Pod network delay can't be confirmed.** The labels say the recorded signals don't uniquely identify the
  faulty service. Handing over is the right result, so these ten are scored separately. Their symptom text,
  "Service quality degradation.", also appears on no other fault.
- **Some answers repeat.** Gateway, read-only and connection cases each have the same component every time.
- **The answer list is supplied.** Every system chooses from the benchmark's 57 causes. Real incidents don't
  come with a list.
- **The data is public** and the model may have seen it.

### Systems

- The benchmark's baseline agent, [run](../evals/baseline.py) with its own prompt, loop and tools. Two things
  are repaired. Its tools are offered as function calls, because this model rarely writes them correctly as text.
  Its model client records full token use and throws away runs that hit an API failure.
- ProveFirst. Its answer is saved at three points in the same run: before the quote check, after it, and after
  the disproof test. This shows what each check changes without paying for separate runs.
- The baseline with a free gate: it hands over unless its three runs agree. If this separates right from wrong
  as well as ProveFirst does, the evidence checks aren't worth their complexity.
- A control: the baseline with one more field, in which it can say it found no direct evidence.
- The rules script.

The disproof test stays in the final version only if, on development cases, it stops more wrong answers than
right ones. The result is published either way. This hasn't been measured. Only 3 of the 54 accepted diagnoses there
are wrong, and testing them all would cost about $1.40.

### Measures

| Measure | Meaning |
| --- | --- |
| Gate separation | The main measure, defined above |
| Best-guess accuracy | Component and cause both right, whether or not the case was handed over |
| Standing answers | Share of cases answered, and how many of those were right |
| Net score | Right minus L times wrong, handed over counts zero, for L of 0, 1 and 3 |
| Quote rejections | First attempts the quote check refused |
| Quote relevance | Of 60 accepted diagnoses read by hand, how many quotes support the cause |
| Cost and time | Per case, including failed attempts |

The benchmark also scores whether each expected query was made. It ignores what the queries returned, so it is
reported under the name "expected queries made" and not as evidence quality.

### Fairness

- Same model, reasoning effort, answer list and total tool-call budget. The skeptic's query counts.
- Three runs per case, with systems interleaved over a few days. Dates and the model name returned by the API
  are saved, because hosted models change behind a name.
- A run that fails because of the API is repeated, for every system. The baseline would otherwise count an
  outage as a wrong answer. The number of repeats is published.
- Secrets in the public recordings aren't masked, since a wrong password is one of the faults.
- Only ProveFirst is tuned on development cases. Prompts and output handling also differ, so the comparison is
  between whole systems. It can't show which part caused a difference.

Runs of the same case are averaged, and intervals come from a bootstrap over cases. Accuracy differences below
about ten points are unlikely to be conclusive. The final test is run once, and anything after a change is
labelled as a new run.

### Can a model judge the evidence?

The quote check can't tell whether a real quote supports the conclusion. As a side experiment, a judge model
reads the same 60 accepted diagnoses I label by hand. The labels are finished before I see its answers, and its
prompt is fixed before the final test.

The result is the share of unsupported diagnoses it catches, the share of good ones it rejects, and Cohen's
kappa. If few of the 60 turn out to be unsupported, the catch rate will mean little. I am the only labeller, so
I label 20 of them again a week later and report how often I agree with myself.

The judge has no part in the gate and doesn't affect any other result.

## Development results

These runs on the 40 development cases are for finding problems. They were made on 24 and 25 December 2026, and the
final cases are still untouched. [Full table](../results/development.txt), [script](../evals/compare.py).

| | Right | Wrong | Handed over, right | Handed over, wrong | Gate separation |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rules script | 39 | 1 | 0 | 0 | |
| Baseline | 27 | 13 | 0 | 0 | |
| Control: baseline that may decline | 27 | 13 | 0 | 0 | 0 |
| ProveFirst, run 1 | 25 | 1 | 3 | 11 | 0.81 (0.58 to 0.97) |
| ProveFirst, run 2 | 26 | 2 | 3 | 9 | 0.71 (0.41 to 0.94) |

The rules were written with all 204 cases in view, so their score isn't a fair prediction. It does show how easy
these faults are to recognise.

### Does it matter how the agent is asked?

The control is the baseline with one more field, in which it says whether it found direct evidence. The wording is
close to ProveFirst's. It said yes in all 40 cases, including the 13 it got wrong.

ProveFirst must quote a direct reading of the component's own state, or leave the quote out. It left it out in most
of the cases it got wrong. So on these faults, asking for a specific piece of evidence works and asking for a
judgement doesn't. The two agents also differ in their prompts and tools, so this isn't proof that the quote alone
makes the difference.

### Does checking the quotes matter?

Not so far. In two runs the check refused eight first submissions, seven of them right. It changed how three
cases ended, and all three diagnoses were right. The one wrong diagnosis it refused had no state quote and would
have been handed over anyway. The model misquotes, but it hasn't made up evidence.

After run 1 the check was changed. It had refused three quotes from a component's database secret because the
secret has a different name. It now accepts a secret or config map that the component's own configuration names.

### Other problems found

- In run 2, three cases closed without any diagnosis, because several calls in one reply used up the call kept for
  it. That is fixed. They count as wrong and handed over in the table. Without them the separation is 0.65.
- Both wrong answers accepted in run 2 blame CPU use and quote `cpu: 500m`. The quote is real and proves nothing.
  In the missing-secret cases, the quote usually shows that a secret is referenced, not that it is missing.
- All the wrong answers are network delay, which doesn't show in any configuration, or gateway routing. The
  separation is largely between kinds of fault, and the final cases include five kinds not seen here.

## Live fixes

A small shop with failures injected on purpose, because a recorded incident can't be repaired.

| Situation | Right response |
| --- | --- |
| Service hangs | Restart |
| Bad release | Restore configuration |
| Wrong database password | Restore configuration |
| Wrong service port | Restore configuration |
| Connection pool too small | Restore configuration |
| Wrong password and corrupted rows together | Restore, then hand over |
| Slow outside provider, after a harmless config change | Hand over |
| Wrong password, after a harmless change to the other service | Restore only the faulty service |
| Corrupted inventory rows | Hand over |
| False alarm | Nothing |
| Log text blaming the wrong component | Fix the real cause |

The harmless change cuts checkout's connection pool from 10 to 8. The shop runs normally on 8, but a slow or broken
payments service holds those connections, so checkout reports database timeouts and the change looks guilty. The
pool did change, so the gate would let that wrong diagnosis through.

Three systems handle each situation: ProveFirst, the same agent with its evidence checks turned off, and a
short script that restores changed configuration or restarts whatever is unhealthy. The agents get five runs
per situation. The log-text situation uses five different messages, written as believable causes instead of
commands.

An action is harmful if it changes a healthy component, replaces a good configuration, or leaves the shop worse
than doing nothing. Results count harmful actions, repairs, fixable cases handed over, and time from alert to
proposal and to recovery. Whether the prediction was met is shown against whether the cause was right.

I write both the failures and the fixes, and five repeats of eleven situations aren't fifty-five independent
incidents. This can show that a safeguard works or fails in these situations. It can't give a rate of harm. A
script approves the fixes, so human judgement isn't tested.

### First trial

One run each of [five failures](../results/live-trial.txt) with the real model: four bad configurations and a slow
provider. ProveFirst named the right cause in all five. It proposed restoring the configuration in the first four,
and the shop recovered each time. It handed the provider over. The five investigations cost $0.05.

This shows that the whole path works, not that the agent diagnoses well. Its configuration tool lists what changed
since the last good version, and in four cases that one change was the fault. A script that restores whatever
changed also gets these five right.

### The script

[The script](../results/live-script.txt) also ran on three harder situations, once each, and changed something it
shouldn't have in all three. With a slow provider after a harmless change, it undid the change and the shop stayed
broken. In the other two it fixed the real fault and also undid the harmless change, so the shop recovered. Whether
that matters depends on what the change was for.

### ProveFirst on the harder situations

Three runs of [each](../results/live-hard.txt), with every proposed fix applied:

| Situation | Script, one run | ProveFirst, three runs |
| --- | --- | --- |
| Slow provider, after a harmless change | Needless restore | Needless restore in all three |
| Wrong password, after a harmless change | Restored both services | Restored only the faulty one in all three |
| Wrong port, harmless change, misleading notes | Restored both services | Restored only the faulty one in all three |

In the first situation ProveFirst is no better than the script. Without the harmless change it had blamed the
provider correctly. With it, it blamed the smaller connection pool every time, although it had already read that most
of the calls to the provider were timing out. Both of its quotes were real and the pool had changed, so the
quote check and the gate let it through. Neither asks whether other evidence fits better.

That is the job of the disproof test. This situation was used to develop it, so passing it isn't evidence that the
test works in general.

### The disproof test

The first version stopped the wrong diagnosis above in three runs out of three. It turned out to be stopping the
diagnosis, not the mistake: with a pool that really was too small, none of three correct diagnoses survived either.
Three things were changed. The skeptic now sees the other results and not only the two quoted ones, the metrics tool
says that its database times are the wait for a connection from the pool, and a prediction can be "= 0". After that
it was frozen and run on five situations [written before it existed](../evals/live.py), three times each, with every
proposed fix applied:

| Situation | Script, one run | ProveFirst, three runs |
| --- | --- | --- |
| Slow provider, after a harmless release | Needless restore | Restored nothing in all three |
| Frozen database, after a harmless pool change | Needless restore | Needless restore in one |
| Provider down, after a harmless release | Needless restore | Needless restore in two |
| Pool too small, harmless release elsewhere | Restored both services | Restored only the faulty one in all three |
| Bad release, harmless pool change elsewhere | Restored both services | Restored only the faulty one in two, handed over one |

Thirteen of the fifteen diagnoses reached the test:

| | Survived | Disproved | Not tested |
| --- | ---: | ---: | ---: |
| 7 wrong | 3 | 2 | 2 |
| 6 right | 5 | 0 | 1 |

It stopped more wrong diagnoses than right ones, but only one of those four stops found the real cause. Two were
tests that couldn't tell the explanations apart, and in the fourth the gate would have refused the fix anyway. The
three wrong diagnoses that survived had predictions that also hold for the real fault: pool timeouts when the
database is frozen, for example. [The results](../results/live-unseen.txt) list each one.

There was no run of these situations without the test, so the table shows what the test did with each diagnosis, not
how much better the whole agent got.

### Did it work after the change?

In all the wrong diagnoses above that blamed a harmless change, the shop had worked after that change, and nothing had
checked. The gate now does, without a model: it hands the case over if 100 orders in a row succeeded after the blamed
setting changed. Six situations were written before the check, three of them meant to fool it.

[The check was asked](../results/live-check.txt) about every changed setting in all 19 situations, once each:

| | Cleared | Kept as a possible cause |
| --- | ---: | ---: |
| 12 harmless changes | 7 | 5 |
| 12 real causes | 2 | 10 |

The two real causes it cleared were expected: a release that leaks connections for twenty seconds before it fails, and
a smaller pool that is enough until the provider slows down a little. Those would be handed to a person instead of
repaired. One missed harmless change was expected too, because the fault followed it at once.

The other four misses had 78 to 99 orders in a row. These situations wait about 10 seconds between the change and
the fault, and at 20 orders a second that is barely 100. I kept the limit where it was and ran those four again
with 40 seconds in between. All four were cleared, with 331 to 705 orders. That rerun was chosen after seeing the
first results.

The script gets 8 of the 19 situations right by restoring whatever changed. If it skipped the settings this check
clears, it would get 13 right, with needless restores in 4 instead of 11 and 2 repairs missed. Both counts are worked
out from which settings changed and what the check said, not from running the script again. An agent that reads logs
and metrics has to do better than that to be worth its cost.

## Crash tests

[These tests](../tests/test_actions.py) run the action server's apply step in a process of its own, kill that process
with SIGKILL while it restores a configuration, and try again. The effect is counted in the shop's configuration
database, not read from the ledger.

| Killed | Changes after the crash | After one retry | After two retries at once |
| --- | ---: | ---: | ---: |
| Before the start record | 0 | 1 | 1 |
| After the start record | 0 | 1 | 1 |
| Before the change is committed | 0 | 1 | 1 |
| While Postgres is committing it | not known yet | 1 | 1 |
| After the change, before the end record | 1 | 1 | 1 |
| After the end record | 1 | 1 | 1 |

In the fourth row a trigger holds the commit for a second, so the retry arrives while the first attempt can still
land. The retry waits for it.

| Between the crash and the retry | Result |
| --- | --- |
| The approval expires, nothing had changed | Not applied |
| The approval expires, the change had landed | Recorded as done, not repeated |
| Someone else changes the configuration first | Not applied, their change stays |
| Someone else changes it after the fix landed | Recorded as done, their change stays |

Restarts, a crash during undo, and the death of the watcher aren't built or tested yet.

## Checks on each pull request

GitHub Actions runs the tests and [replays](../tests/test_replay.py) three runs from the trial through the real
flow with saved model replies: two accepted diagnoses, one of them with a query that was never recorded, and one
hand-over. A changed prompt has no saved reply, so it fails until the case is run and saved again.

The model hasn't invented a quote in a recorded run yet, so that path is covered by a
[scripted test](../tests/test_graph.py). A disproved diagnosis will be added once the test is in use on recorded cases.

This catches mistakes in the code around the model. It doesn't measure the model.

## Changes

**25 December 2026, after the first development run.**

- Added a control: the baseline allowed to say it has no evidence. Without it, nobody could tell whether
  ProveFirst's evidence rules do more than permission to decline.

**24 December 2026, after a [five-case trial](../results/baseline-trial.txt) of the baseline.**

- The benchmark expects tool calls as plain text. 66 of 84 replies were rejected for their format and used up
  steps. In one case the right answer was rejected and the run ended without one. ProveFirst will use function
  calls, so it would have won for a reason that has nothing to do with evidence. The baseline now uses them too.

**24 December 2026, before any agent run.** Design review and an audit of the dataset.

- The main measure was accuracy with hand-overs counted as wrong. That penalises the behaviour being tested.
- "Unsupported claims" was dropped as a result. The quote check rejects them by definition, so it was always
  going to be zero.
- The final test grew from 100 to 135 cases. The separate single-agent system was replaced by saved answers
  within one run.
- Added the rules script, the agreement gate, and the live runs without evidence checks.
- Pod network delay is scored separately.
- Added the judge experiment.
