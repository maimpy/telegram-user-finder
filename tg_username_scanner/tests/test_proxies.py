import asyncio
import sys
from pathlib import Path

# Додаємо корінь проєкту на sys.path, щоб пакети (config) були видимі
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telethon import TelegramClient
from telethon.sessions import MemorySession

from config import API_ID, API_HASH, PROXIES_FILE


def load_proxies(filepath=PROXIES_FILE):
    result = []
    with open(filepath, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            ip, port, user, pwd = line.split(':')
            result.append((ip, int(port), user, pwd))
    return result


async def test_proxy(ip, port, user, pwd, protocol):
    proxy = {
        'proxy_type': protocol,
        'addr': ip,
        'port': port,
        'username': user,
        'password': pwd,
        'rdns': True,
    }
    client = TelegramClient(
        MemorySession(), API_ID, API_HASH,
        proxy=proxy, connection_retries=1, timeout=15,
    )
    try:
        await asyncio.wait_for(client.connect(), timeout=15)
        return True, None
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def main():
    proxies = load_proxies()
    print(f"Тестуємо {len(proxies)} проксі...\n")

    for protocol in ["http", "socks5"]:
        print(f"\n=== Протокол: {protocol} ===")
        working = 0
        for ip, port, user, pwd in proxies:
            ok, err = await test_proxy(ip, port, user, pwd, protocol)
            status = "✅" if ok else "❌"
            print(f"{status} {ip}:{port} — {'OK' if ok else (err or '')[:90]}")
            if ok:
                working += 1
        print(f"Результат: {working}/{len(proxies)} працюючих з {protocol}")


if __name__ == '__main__':
    asyncio.run(main())