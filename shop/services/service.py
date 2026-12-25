"""What checkout and payments share: configuration, metrics, health and the web server."""

import asyncio
import logging
import os
import socket
import time
from collections.abc import Callable
from contextlib import asynccontextmanager

import httpx
import psycopg
import uvicorn
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

log = logging.getLogger("shop")


class Service:
    def __init__(self, name: str, handler: Callable, destinations: tuple[str, ...]):
        self.name, self.handler = name, handler
        self.http = httpx.AsyncClient(timeout=2)
        self.config: dict = {}
        self.revision = 0

        resource = Resource({"service.name": name, "service.instance.id": socket.gethostname()})
        # The default is every 60 seconds, too slow to see whether a fix worked.
        reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=2000)
        meter = MeterProvider([reader], resource).get_meter("shop")
        self.requests = meter.create_counter("requests")
        self.calls = meter.create_counter("outgoing_calls")
        self.call_seconds = meter.create_histogram("outgoing_call_seconds", unit="s")
        # A counter isn't exported until it is used, and "no errors" would look like "no data".
        for outcome in ("ok", "error"):
            self.requests.add(0, {"outcome": outcome})
        for destination in destinations:
            for outcome in ("ok", "error", "timeout"):
                self.calls.add(0, {"destination": destination, "outcome": outcome})

    @asynccontextmanager
    async def timed(self, destination: str):
        """Count and time a call to something else, including one that times out."""
        started, outcome = time.perf_counter(), "error"
        try:
            yield
            outcome = "ok"
        except (httpx.TimeoutException, PoolTimeout):
            outcome = "timeout"
            raise
        finally:
            labels = {"destination": destination, "outcome": outcome}
            self.calls.add(1, labels)
            self.call_seconds.record(time.perf_counter() - started, labels)

    @asynccontextmanager
    async def database(self):
        """A connection from the pool. Only the wait for it is timed."""
        async with self.timed("database"):
            connection = await self.pool.getconn()
        try:
            async with connection:
                yield connection
        finally:
            await self.pool.putconn(connection)

    async def post(self, destination: str, url: str, body: dict) -> dict:
        async with self.timed(destination):
            response = await self.http.post(url, json=body)
            response.raise_for_status()
            return response.json()

    async def _handle(self, request: Request) -> JSONResponse:
        outcome = "error"
        try:
            result = await self.handler(self, await request.json())
            outcome = "ok"
            return JSONResponse(result)
        except (httpx.HTTPError, psycopg.Error) as error:
            log.error("request failed: %s: %s", type(error).__name__, str(error).strip())
            return JSONResponse({"error": "internal error"}, 500)
        finally:
            self.requests.add(1, {"outcome": outcome})

    async def _health(self, request: Request) -> JSONResponse:
        # About this process only. A wrong password must not look like something a restart fixes.
        return JSONResponse({"revision": self.revision})

    async def _latest(self) -> tuple[int, dict]:
        async with await psycopg.AsyncConnection.connect(
            os.environ["CONFIG_DB"], connect_timeout=2
        ) as db:
            row = await db.execute(
                "SELECT revision, content FROM current JOIN history USING (service, revision) "
                "WHERE service = %s",
                (self.name,),
            )
            return await row.fetchone()

    async def _run(self) -> None:
        """Serve with one revision until there is another."""
        c = self.config
        login = f"host={c['db_host']} user={c['db_user']} password={c['db_password']} dbname=shop"
        app = Starlette(routes=[Route("/", self._handle, methods=["POST"])])
        server = _server(app, c["port"])
        async with AsyncConnectionPool(
            login, min_size=1, max_size=c["pool_size"], timeout=1, open=False
        ) as self.pool:
            log.info("running revision %s, release %s", self.revision, c["release"])
            serving = asyncio.create_task(server.serve())
            while not serving.done():
                await asyncio.sleep(1)
                try:
                    latest, _ = await self._latest()
                except psycopg.OperationalError as error:
                    log.warning("configuration can't be read, keeping it as it is: %s", error)
                    continue
                if latest != self.revision:
                    server.should_exit = True
                    break
            await serving

    async def run(self) -> None:
        health = _server(Starlette(routes=[Route("/health", self._health)]), 9000)
        asyncio.create_task(health.serve())
        while True:
            self.revision, self.config = await self._latest()
            await self._run()


def _server(app: Starlette, port: int) -> uvicorn.Server:
    config = uvicorn.Config(
        app, host="0.0.0.0", port=port, log_level="warning", timeout_graceful_shutdown=1
    )
    server = uvicorn.Server(config)
    # Two servers share this process, so neither may take over its signals.
    server.install_signal_handlers = lambda: None
    return server


def start(name: str, handler: Callable, destinations: tuple[str, ...]) -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s %(message)s", level="INFO")
    logging.getLogger("httpx").setLevel("WARNING")
    asyncio.run(Service(name, handler, destinations).run())
