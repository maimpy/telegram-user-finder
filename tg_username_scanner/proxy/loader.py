import os

from config import PROXIES_FILE, PROXY_PROTOCOL


def load_proxies_from_file(filepath=PROXIES_FILE, proxy_type=PROXY_PROTOCOL):
    """Читає файл IP:PORT:USER:PASS і повертає список словників для Telethon."""
    proxies = []
    if not os.path.exists(filepath):
        print(f"⚠️  Файл '{filepath}' не знайдено. Проксі не завантажено.")
        return proxies

    with open(filepath, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(":")
            if len(parts) != 4:
                print(f"⚠️  Рядок {line_num}: очікується 4 частини, отримано {len(parts)}. Пропускаємо.")
                continue
            ip, port, username, password = parts
            try:
                port_int = int(port)
            except ValueError:
                print(f"⚠️  Рядок {line_num}: некоректний порт '{port}'. Пропускаємо.")
                continue
            proxies.append({
                "proxy_type": proxy_type,
                "addr": ip,
                "port": port_int,
                "username": username,
                "password": password,
                "rdns": True,
            })

    print(f"✅ Завантажено {len(proxies)} проксі з '{filepath}' (протокол: {proxy_type})")
    return proxies


def assign_proxies_to_sessions(proxy_list, session_names):
    """Розподіляє проксі між сесіями по одному. Зайві — в резерві."""
    assignment = {}
    for i, session_name in enumerate(session_names):
        assignment[session_name] = proxy_list[i] if i < len(proxy_list) else None
    return assignment