"""Isolated Assistant scenarios."""

import asyncio


async def wait_for_checks(service, count):
    async with asyncio.timeout(3):
        while True:
            rows = service.store.entries()
            if rows and len(rows[0].get("history", [])) == count:
                return rows[0]
            await asyncio.sleep(0.01)
