"""What the agent can read about the shop, as an MCP server. Nothing here changes anything.

It runs as its own process because it has the shop's read login and reads logs through Docker.
"""

import subprocess
import sys
from pathlib import Path
from typing import Literal

import httpx
import psycopg
from mcp.server import MCPServer

sys.path.insert(0, str(Path(__file__).parent))
import shop

READER = shop.CONFIG_DB.replace("postgres:postgres", "reader:reader")
WINDOW = 30
Service = Literal["checkout", "payments"]
server = MCPServer("shop", log_level="WARNING")


def _query(query: str) -> list[dict]:
    answer = httpx.get(f"{shop.PROMETHEUS}/api/v1/query", params={"query": query})
    return answer.raise_for_status().json()["data"]["result"]


@server.tool()
def GetMetrics(service: Service) -> str:
    """Requests a service answered and calls it made to others, over the last 30 seconds.

    Lines look like "  error: 12" and "  payments timeout: 12, taking 1.90 s on average". Outcomes are
    ok, error and timeout. Checkout calls the database and payments. Payments calls the database and
    the provider. For the database, only the wait for a connection from the service's own pool is
    counted, not the queries.
    """
    chosen = f'{{job="{service}"}}[{WINDOW}s]'
    requests = _query(f"sum by (outcome) (increase(requests_total{chosen}))")
    if not requests:
        return f"Not recorded: {service} has sent no metrics for {WINDOW} seconds."
    lines = [f"{service}, last {WINDOW} seconds", "requests answered"]
    lines += [f"  {r['metric']['outcome']}: {float(r['value'][1]):.0f}" for r in requests]
    lines.append("calls made to others")
    by = "sum by (destination, outcome)"
    seconds = {
        tuple(sorted(r["metric"].items())): float(r["value"][1])
        for r in _query(f"{by} (increase(outgoing_call_seconds_sum{chosen}))")
    }
    for r in _query(f"{by} (increase(outgoing_calls_total{chosen}))"):
        count, labels = float(r["value"][1]), r["metric"]
        line = f"  {labels['destination']} {labels['outcome']}: {count:.0f}"
        spent = seconds.get(tuple(sorted(labels.items())))
        if count and spent is not None:
            line += f", taking {spent / count:.2f} s on average"
        lines.append(line)
    return "\n".join(lines)


@server.tool()
def GetLogs(service: Literal["checkout", "payments", "shop-db"], lines: int = 40) -> str:
    """The latest log lines of a service or of the shop's database."""
    command = [*shop.COMPOSE, "logs", "--no-log-prefix", "--tail", str(lines), service]
    done = subprocess.run(command, capture_output=True, text=True, check=True)
    return done.stdout or "No log lines."


@server.tool()
def GetConfiguration(service: Service) -> str:
    """The configuration a service should be running, and how it differs from the last good one.

    Lines look like "  port: 8000" and "  port: 8001, was 8000 in revision 1".
    """
    with psycopg.connect(READER) as db:
        revision, content, changed = db.execute(
            "SELECT revision, content, changed_at FROM current "
            "JOIN history USING (service, revision) WHERE service = %s",
            (service,),
        ).fetchone()
        good = db.execute(
            "SELECT revision, content FROM history WHERE service = %s AND good "
            "ORDER BY revision DESC LIMIT 1",
            (service,),
        ).fetchone()
    lines = [f"{service}, revision {revision}, set at {changed:%Y-%m-%d %H:%M:%S} UTC"]
    if good:
        lines.append(f"last revision marked good: {good[0]}")
    for name, value in content.items():
        secret = "password" in name
        line = f"  {name}: {'(hidden)' if secret else value}"
        if good and good[1].get(name) != value:
            was = "a different value" if secret else good[1].get(name)
            line += f", was {was} in revision {good[0]}"
        lines.append(line)
    return "\n".join(lines)


if __name__ == "__main__":
    server.run("stdio")
