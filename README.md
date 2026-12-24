# ProveFirst

ProveFirst is an on-call agent that has to prove the cause of an incident before it can fix anything.

Given an alert, it queries logs, metrics and configuration through read-only tools and writes down what it
thinks is wrong. Each claim must quote the tool output it relies on, and code checks that the quote is
really there. A second agent then tries to disprove the claim. If the claim holds, ProveFirst proposes one
fix from a short list, predicts how the system should recover, and waits for a person to approve it.

If it can't prove a cause, it hands the case over with the evidence it collected.

## Status

Early. The design and the evaluation protocol are written, and the code is being built in this order:

1. Run the benchmark's own agent to get a baseline
2. Evidence gateway and a single investigating agent
3. Proof check, second agent and the final benchmark run
4. A small live shop with approved fixes, undo and crash tests

There are no results yet. They will be added here as they are measured.

## Testing

Diagnosis is tested on 100 held-out incidents from
[Cloud-OpsBench](https://github.com/LLM4Ops/Cloud-OpsBench), against that project's baseline agent running
on the same model. Fixing is tested on a small shop application with injected failures, because a recorded
incident can't be repaired. None of the data comes from a real company or real customers.

## Documentation

- [Architecture](docs/architecture.md): components, the proof check, and how a fix survives a crash
- [Evaluation](docs/evaluation.md): cases, metrics and scoring rules, fixed before the agent was written
- [Decisions](docs/decisions.md): choices made and the options turned down

## Credits

The recorded incidents, their tool server, the baseline agent and the diagnosis scorer come from
Cloud-OpsBench (MIT licence).

ProveFirst is released under the [MIT licence](LICENSE).
