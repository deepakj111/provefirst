"""Takes an order, has it paid, and marks it paid."""

from service import Service, log, start

# Release 1.0.1 is harmless. 1.1 expects a renamed column, and nobody ran the migration.
TOTAL_COLUMN = {"1.0": "total", "1.0.1": "total", "1.1": "total_cents"}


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
    return {"order_id": order_id}


start("checkout", checkout, ("database", "payments"))
