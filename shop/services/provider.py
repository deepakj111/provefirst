"""Stands in for an outside payment company. PUT /delay makes it slow."""

import asyncio

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

delay = 0.1


async def pay(request: Request) -> JSONResponse:
    await asyncio.sleep(delay)
    return JSONResponse({"accepted": True})


async def set_delay(request: Request) -> JSONResponse:
    global delay
    delay = float(await request.json())
    return JSONResponse(delay)


routes = [Route("/", pay, methods=["POST"]), Route("/delay", set_delay, methods=["PUT"])]
uvicorn.run(Starlette(routes=routes), host="0.0.0.0", port=8000, log_level="warning")
