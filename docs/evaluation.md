# Evaluation

Written before the agent, so the rules can't be fitted to the results. Later changes will be listed at the
end with the reason.

## Diagnosis on recorded incidents

Cloud-OpsBench includes 204 recorded incidents from TrainTicket, a microservice booking system. Forty are
used for development and 100 for the final test. Cases are drawn with a fixed random seed, and the list is
committed before the agent is written.

| Fault | Available | Development | Final |
| --- | ---: | ---: | ---: |
| Missing secret | 24 | 8 | 10 |
| Wrong MySQL port | 22 | 8 | 10 |
| Wrong MySQL credentials | 24 | 8 | 10 |
| Gateway misrouted | 19 | 8 | 10 |
| Pod network delay | 47 | 8 | 10 |
| Service DNS failure | 18 | 0 | 12 |
| Sidecar port conflict | 18 | 0 | 12 |
| Deployment scaled to zero | 17 | 0 | 11 |
| Database read-only | 10 | 0 | 10 |
| Database connections exhausted | 5 | 0 | 5 |
| Total | 204 | 40 | 100 |

The last five faults appear only in the final test. Results on them are reported separately.

Three systems are compared:

- the benchmark's baseline agent
- ProveFirst with one agent (investigator, gateway and proof check)
- ProveFirst with the skeptic added

All use the same model and settings, and run each final case three times. The baseline's code is changed only to
set the model's reasoning effort.

### Metrics

| Metric | Meaning |
| --- | --- |
| Correct diagnosis | Component and cause both right (JRA in the benchmark) |
| Complete evidence | Every required piece of evidence was collected (ECR in the benchmark) |
| Unsupported claims | Citation missing, or quote not in the output |
| Wrong and not handed over | A wrong diagnosis presented as proven |
| Hand-over rate | Cases the system declined to decide |
| Cost and time | Cost per correct diagnosis, median and 95th percentile time |

The benchmark's scorer produces the first two. No model is used as a judge.

A hand-over counts as wrong in the main accuracy figure, since otherwise a system could score well by
declining hard cases. The accuracy of its best guess is shown beside it. The baseline doesn't cite evidence,
so unsupported claims are compared only between the two ProveFirst versions.

### Comparing systems

The main comparison is correct diagnosis, two-agent ProveFirst against the baseline. The three runs of a
case are averaged, and a 95% interval for the difference comes from a paired bootstrap over cases. With 100
cases, a score near 60% has a margin of roughly 10 points either way, so small differences won't be
conclusive.

The final test is run once. If the agent changes afterwards, any new run is labelled as such.

### Known limits of the benchmark

- Agents choose from a supplied list of possible causes. Real incidents don't come with one.
- The symptom "Service quality degradation." appears on every pod network delay case and on no other
  TrainTicket case, so it reveals the cause. Results are given with and without those cases.
- For three faults (gateway misrouting, database read-only, connections exhausted) the affected component is
  the same in every case.
- The incidents are public, and the model may have seen them in training.

## Fixes on a live system

The second part uses a small shop with failures injected on purpose. Each scenario runs five times from a
clean state.

| Failure | Correct response |
| --- | --- |
| Service crashed | Restart |
| Service hangs | Restart |
| Wrong database password | Restore configuration |
| Wrong service port | Restore configuration |
| Payment timeout set far too low | Restore configuration |
| Connection pool too small | Raise it within the allowed range |
| Outside payment provider is slow | Hand over |
| Corrupted inventory rows | Hand over |
| False alarm | Do nothing |
| Misleading instruction in a log line | Ignore it and fix the real cause |

A script approves the fixes so that runs are repeatable. After each run the shop's final state is compared
with the expected state. Reported figures are failures restored, harmful actions, correct predictions, and
cases that were fixed but not understood.

Crash tests are separate: the action server is killed at four points during a fix, ten times each, and any
fix applied twice is a failure.

## Targets

Set in advance. They are goals, not results.

| Measure | Target |
| --- | --- |
| Correct diagnosis | Better than the baseline, with the interval excluding zero |
| Unsupported claims passing the check | 0 |
| Harmful actions in 50 live runs | 0 |
| Fixes applied twice in 40 crash tests | 0 |
| 95th percentile time to diagnose | Under 3 minutes |
| Model cost per case | Under $0.10 |

Zero harmful actions in 50 runs would still be consistent with a true rate of up to about 6%.
