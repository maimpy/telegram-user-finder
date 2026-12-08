import asyncio
import sys
from pathlib import Path

# Додаємо корінь проєкту на sys.path, щоб пакети (db, config) були видимі
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import Database


async def test():
    db = Database()
    await db.connect()
    print("✅ Підключення до Postgres успішне, таблиці створено")
    await db.close()


if __name__ == "__main__":
    asyncio.run(test())