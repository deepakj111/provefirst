"""Places 20 orders a second and ignores what happens to them.

Given a note, it places two orders a second with that note on each instead.
"""

import asyncio
import contextlib
import random
import sys

import httpx

NOTE = {"note": sys.argv[1]} if len(sys.argv) > 1 else {}


async def order(http: httpx.AsyncClient) -> None:
    with contextlib.suppress(httpx.HTTPError):
        body = {"total": random.randint(100, 9999)} | NOTE
        await http.post("http://checkout:8000/", json=body)


async def main() -> None:
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(timeout=5, limits=limits) as http, asyncio.TaskGroup() as orders:
        while True:
            orders.create_task(order(http))
            await asyncio.sleep(0.5 if NOTE else 0.05)


asyncio.run(main())
