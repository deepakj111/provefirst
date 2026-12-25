"""Save the model's replies from a finished run, so the case can be replayed without a model.

Each reply is stored under a hash of the request it answered. If the prompt, the tools or the flow
change, the next request has no saved reply and the replay fails. Run the case again and save it.

Usage: uv run evals/replay.py startup/1 --run 1
"""

import argparse
import asyncio
import hashlib
import json
import tempfile
from pathlib import Path

import agent
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from provefirst.model import MODEL, SETTINGS

RECORDINGS = agent.ROOT / "tests/recordings"


def recording(name: str) -> Path:
    return RECORDINGS / f"{name.replace('/', '-')}.json"


def fingerprint(messages: list[dict], options: dict) -> str:
    request = json.dumps([MODEL, SETTINGS, messages, options], sort_keys=True)
    return hashlib.sha256(request.encode()).hexdigest()[:16]


class Replay:
    """Stands in for the model and answers only requests it has seen before."""

    def __init__(self, name: str):
        self.name = name
        self.replies = json.loads(recording(name).read_text())

    def call(self, messages: list[dict], **options) -> dict:
        try:
            return self.replies[fingerprint(messages, options)]
        except KeyError:
            raise LookupError(
                f"{self.name} has no saved reply for this request ({len(messages)} messages). "
                "If the change was intended, run the case again with evals/agent.py under a new "
                "--run number and save it with evals/replay.py."
            ) from None


class Recorder:
    """Gives the replies of a finished run again, in order, and notes the request for each."""

    def __init__(self, replies: list[dict]):
        self.left = iter(replies)
        self.saved: dict[str, dict] = {}

    def call(self, messages: list[dict], **options) -> dict:
        reply = next(self.left)
        self.saved[fingerprint(messages, options)] = reply
        return reply


async def replies_of(name: str, folder: Path) -> list[dict]:
    async with AsyncSqliteSaver.from_conn_string(str(folder / "progress.db")) as saver:
        progress = await saver.aget({"configurable": {"thread_id": name}})
    replies = []
    for message in progress["channel_values"]["messages"][2:]:
        if message["role"] == "assistant":
            # Leave out Gemini's signatures. Only Gemini reads them.
            calls = [
                {key: call[key] for key in ("id", "type", "function")}
                for call in message["tool_calls"]
            ]
            replies.append({"role": "assistant", "tool_calls": calls})
        elif message["role"] == "user":
            # The flow asks again after a reply without a tool call, and doesn't keep that reply.
            replies.append({"role": "assistant"})
    return replies


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("case", help="for example startup/1")
    parser.add_argument("--run", type=int, default=1, help="which run to save")
    args = parser.parse_args()

    finished = agent.ROOT / "runs/agent" / f"run-{args.run}" / args.case
    recorder = Recorder(asyncio.run(replies_of(args.case, finished)))
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(agent.run(args.case, Path(folder), recorder))
        note = (Path(folder) / "note.txt").read_text()
    if note != (finished / "note.txt").read_text():
        parser.error("the code has changed since this run, so it ends differently now")
    recording(args.case).write_text(json.dumps(recorder.saved, indent=1) + "\n")
    print(f"saved {len(recorder.saved)} replies to {recording(args.case)}")


if __name__ == "__main__":
    main()
