"""Places 20 orders a second and ignores what happens to them."""

import asyncio
import contextlib
import random

import httpx


async def order(http: httpx.AsyncClient) -> None:
    with contextlib.suppress(httpx.HTTPError):
        await http.post("http://checkout:8000/", json={"total": random.randint(100, 9999)})


async def main() -> None:
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(timeout=5, limits=limits) as http, asyncio.TaskGroup() as orders:
        while True:
            orders.create_task(order(http))
            await asyncio.sleep(0.05)


asyncio.run(main())
