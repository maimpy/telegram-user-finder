import asyncio

from db import Database


async def test():
    db = Database()
    await db.connect()
    print("✅ Підключення до Postgres успішне, таблиці створено")
    await db.close()


if __name__ == "__main__":
    asyncio.run(test())