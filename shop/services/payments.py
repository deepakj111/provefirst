"""Charges an order through the outside provider and keeps a record."""

from service import Service, start


async def charge(service: Service, body: dict) -> dict:
    await service.post("provider", "http://provider:8000/", {"amount": body["amount"]})
    async with service.database() as db:
        await db.execute("INSERT INTO charges VALUES (%s, %s)", (body["order_id"], body["amount"]))
    return {"charged": body["amount"]}


start("payments", charge, ("database", "provider"))
