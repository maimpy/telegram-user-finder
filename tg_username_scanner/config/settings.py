import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Не задано змінну '{name}' у файлі .env")
    return value


# Секрети
DATABASE_URL = _require("DATABASE_URL")
API_ID = int(_require("API_ID"))
API_HASH = _require("API_HASH")

# Налаштування акаунтів і проксі
ACCOUNT_SESSIONS = ["session_1", "session_2"]
PROXIES_FILE = "proxies.txt"
PROXY_PROTOCOL = "socks5"

# Вихідний файл з результатами
OUTPUT_FILE = "found_existing_users.txt"