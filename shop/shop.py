"""Start the shop from nothing, change its configuration, and see how it is doing.

Usage: uv run shop/shop.py start
       uv run shop/shop.py stop
"""

import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg
from psycopg.types.json import Jsonb

COMPOSE = ["docker", "compose", "-f", str(Path(__file__).with_name("compose.yaml"))]
CONFIG_DB = "postgresql://postgres:postgres@localhost:15432/config"
PROMETHEUS = "http://localhost:19090"
PROVIDER = "http://localhost:18002"


def compose(*command: str) -> None:
    done = subprocess.run([*COMPOSE, *command], capture_output=True, text=True, check=False)
    if done.returncode:
        raise RuntimeError(f"docker compose {command[0]} failed\n{done.stderr[-2000:]}")


def stop() -> None:
    compose("down", "--volumes", "--remove-orphans", "--timeout", "2")


def start() -> None:
    """A clean shop, with its first configuration marked as good once orders are going through."""
    stop()
    compose("up", "--detach", "--build", "--wait")
    wait_until(healthy, 60)
    with psycopg.connect(CONFIG_DB) as db:
        db.execute("UPDATE history SET good = true WHERE revision = 1")


def deploy(service: str, **changes) -> int:
    """Give a service a new configuration: the current one with some values changed."""
    with psycopg.connect(CONFIG_DB) as db:
        content, revision = db.execute(
            "SELECT content, (SELECT max(revision) + 1 FROM history h WHERE h.service = c.service) "
            "FROM current c JOIN history USING (service, revision) WHERE service = %s FOR UPDATE OF c",
            (service,),
        ).fetchone()
        db.execute(
            "INSERT INTO history (service, revision, content) VALUES (%s, %s, %s)",
            (service, revision, Jsonb(content | changes)),
        )
        db.execute("UPDATE current SET revision = %s WHERE service = %s", (revision, service))
    return revision


def total(metric: str, seconds: int = 6, **labels: str) -> float | None:
    """How much a counter rose lately, or None if nothing reported it."""
    wanted = ",".join(f'{name}="{value}"' for name, value in labels.items())
    query = f"sum(increase({metric}{{{wanted}}}[{seconds}s]))"
    answer = httpx.get(f"{PROMETHEUS}/api/v1/query", params={"query": query}).raise_for_status()
    result = answer.json()["data"]["result"]
    return float(result[0]["value"][1]) if result else None


def healthy() -> bool:
    # Orders have to be arriving too. A shop nobody can reach has no errors.
    ok = total("requests_total", job="checkout", outcome="ok")
    errors = total("requests_total", job="checkout", outcome="error")
    return ok is not None and ok > 60 and errors == 0


def wait_until(condition, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"{condition.__name__} was not true within {seconds} seconds")
        time.sleep(0.5)


if __name__ == "__main__":
    {"start": start, "stop": stop}[sys.argv[1]]()
