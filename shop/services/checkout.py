"""Takes an order, has it paid, and marks it paid."""

from service import Service, log, start

# Release 1.0.1 is harmless. 1.1 expects a renamed column, and nobody ran the migration. 1.2 works until it
# has leaked every connection in the pool.
TOTAL_COLUMN = {"1.0": "total", "1.0.1": "total", "1.1": "total_cents", "1.2": "total"}
LEAK_EVERY = 40


async def checkout(service: Service, order: dict) -> dict:
    if "note" in order:
        log.info("note from the customer: %r", order["note"])
    column = TOTAL_COLUMN[service.config["release"]]
    # The connection is held while payments is called, so a small pool runs out under load.
    async with service.database() as db:
        row = await db.execute(
            f"INSERT INTO orders ({column}) VALUES (%s) RETURNING id", (order["total"],)
        )
        (order_id,) = await row.fetchone()
        body = {"order_id": order_id, "amount": order["total"]}
        await service.post("payments", "http://payments:8000/", body)
        await db.execute("UPDATE orders SET paid = true WHERE id = %s", (order_id,))
    if service.config["release"] == "1.2" and order_id % LEAK_EVERY == 0:
        await service.pool.getconn()
    return {"order_id": order_id}


start("checkout", checkout, ("database", "payments"))
