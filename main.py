import asyncio
import os
import random
import string
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum

from telethon import TelegramClient, errors, connection

from config import (
    API_ID,
    API_HASH,
    ACCOUNT_SESSIONS,
    PROXIES_FILE,
    PROXY_PROTOCOL,
    OUTPUT_FILE,
)
from db import Database

# --- telethon-floodgate (необов'язково) ---
try:
    from telethon_floodgate import (
        TelegramRateLimitGate,
        RateLimitSpec,
        run_with_flood_wait_retry,
    )
    FLOODGATE_AVAILABLE = True
except ImportError:
    FLOODGATE_AVAILABLE = False
    print("⚠️  telethon-floodgate не встановлено. Використовується базова логіка.")


# ============================================================
# ЗАВАНТАЖЕННЯ ПРОКСІ
# ============================================================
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


PROXIES = assign_proxies_to_sessions(load_proxies_from_file(), ACCOUNT_SESSIONS)


# ============================================================
# СТАНИ АКАУНТА
# ============================================================
class AccountState(Enum):
    ACTIVE = "active"
    COOLING_DOWN = "cooling"
    WARMUP = "warmup"
    BURNED = "burned"


# ============================================================
# ПРОАКТИВНИЙ ШЛЮЗ (telethon-floodgate)
# ============================================================
if FLOODGATE_AVAILABLE:
    flood_gate = TelegramRateLimitGate(
        category_limits={
            "resolve": RateLimitSpec(max_calls=100, window_sec=3600.0),
            "default": RateLimitSpec(max_calls=200, window_sec=3600.0),
        }
    )


# ============================================================
# АДАПТИВНА ЗАТРИМКА
# ============================================================
class AdaptiveDelay:
    def __init__(self, base_delay=1.0, min_delay=1.0, max_delay=15.0, backoff_factor=2.0):
        self.current_delay = base_delay
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.backoff_factor = backoff_factor

    def on_success(self):
        self.current_delay = max(self.min_delay, self.current_delay * 0.9)

    def on_error(self):
        self.current_delay = min(self.max_delay, self.current_delay * self.backoff_factor)

    def get_delay(self):
        return self.current_delay + random.uniform(-0.2, 0.4)


# ============================================================
# МОНІТОРИНГ ЧАСТОТИ
# ============================================================
@dataclass
class RateMonitor:
    window_sec: float = 60.0
    timestamps: deque = field(default_factory=deque)

    def record(self):
        now = time.monotonic()
        self.timestamps.append(now)
        while self.timestamps and now - self.timestamps[0] > self.window_sec:
            self.timestamps.popleft()

    @property
    def rpm(self) -> int:
        return len(self.timestamps)


# ============================================================
# ГЕНЕРАТОР ЮЗЕРНЕЙМІВ
# ============================================================
def generate_random_username(min_len=5, max_len=10):
    length = random.randint(min_len, min(max_len, 32))
    first_char = random.choice(string.ascii_lowercase)
    other_chars = string.ascii_lowercase + string.digits + "_"
    rest = "".join(random.choice(other_chars) for _ in range(length - 1))
    return first_char + rest


# ============================================================
# ПУЛ АКАУНТІВ (стан у Postgres)
# ============================================================
class PersistentAccountPool:
    def __init__(self, session_names, api_id, api_hash, proxies=None):
        self.session_names = session_names
        self.api_id = api_id
        self.api_hash = api_hash
        self.proxies = proxies or {}

        self.clients = {}
        self.states = {}
        self.return_at = {}
        self.flood_count = {}
        self.health = {}
        self.phone_to_session = {}

        self.adaptive_delay = AdaptiveDelay()
        self.monitor = RateMonitor()
        self.db = Database()

    # --------------------------------------------------------
    # Ініціалізація
    # --------------------------------------------------------
    async def initialize(self):
        await self.db.connect()
        saved = await self.db.load_account_states()
        print(f"📂 Стан завантажено з БД ({len(saved)} записів)")

        for name in self.session_names:
            proxy_config = self.proxies.get(name)
            connection_kwargs = {}

            if proxy_config is not None:
                if isinstance(proxy_config, tuple) and len(proxy_config) == 3:
                    host, port, secret = proxy_config
                    connection_kwargs = {
                        "connection": connection.ConnectionTcpMTProxyRandomizedIntermediate,
                        "proxy": (host, port, secret),
                    }
                    print(f"  🔌 {name}: MTProxy {host}:{port}")
                elif isinstance(proxy_config, dict):
                    connection_kwargs = {"proxy": proxy_config}
                    print(f"  🔌 {name}: {proxy_config['proxy_type']} "
                          f"{proxy_config['addr']}:{proxy_config['port']}")
                else:
                    print(f"  ⚠️ {name}: невідомий формат проксі, підключення без проксі.")
            else:
                print(f"  🔌 {name}: без проксі (пряме підключення)")

            client = TelegramClient(
                name, self.api_id, self.api_hash,
                request_retries=3,
                flood_sleep_threshold=0,
                **connection_kwargs,
            )

            try:
                await client.start()
                me = await client.get_me()
                phone = f"+{me.phone}" if me.phone else None
                if not phone:
                    print(f"  ⚠️ {name}: номер телефону недоступний, пропускаємо.")
                    await client.disconnect()
                    continue

                row = saved.get(phone)
                self.clients[phone] = client
                self.phone_to_session[phone] = name
                self.health[phone] = {"success": 0, "fail": 0}
                self.flood_count[phone] = row["flood_count"] if row else 0
                self.states[phone] = AccountState(row["state"]) if row else AccountState.ACTIVE

                if row and row["return_at"] and self.states[phone] == AccountState.COOLING_DOWN:
                    self.return_at[phone] = row["return_at"]

                if self.flood_count[phone] >= 5:
                    self.states[phone] = AccountState.BURNED
                    print(f"  🔥 @{phone}: BURNED (було {self.flood_count[phone]} FloodWait)")
                else:
                    print(f"  ✅ @{phone}: {self.states[phone].value}")

                await self.save_state(phone)

            except Exception as e:
                print(f"  ❌ {name}: помилка підключення — {type(e).__name__}: {e}")

        if not self.clients:
            raise RuntimeError(
                "Жодного акаунта не підключено. Перевірте:\n"
                "  - існування файлів .session;\n"
                "  - доступність проксі;\n"
                "  - коректність DATABASE_URL у .env."
            )

    # --------------------------------------------------------
    # Збереження стану в БД
    # --------------------------------------------------------
    async def save_state(self, phone):
        try:
            await self.db.save_account_state(
                phone=phone,
                session=self.phone_to_session.get(phone, ""),
                state=self.states[phone].value,
                flood_count=self.flood_count.get(phone, 0),
                return_at=self.return_at.get(phone),
            )
        except Exception as e:
            print(f"⚠️ Не вдалося зберегти стан @{phone} у БД: {e}")

    async def _log(self, phone, outcome):
        try:
            await self.db.log_request(phone, "resolve", outcome)
        except Exception as e:
            print(f"⚠️ Не вдалося записати лог у БД: {e}")

    # --------------------------------------------------------
    # Вибір активного акаунта + таймер кулдауну
    # --------------------------------------------------------

    @staticmethod
    def _format_seconds(total: float) -> str:
        total = max(0, int(total))
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    async def get_active_client(self):
        timer_active = False

        while True:
            if self.states and all(s == AccountState.BURNED for s in self.states.values()):
                raise RuntimeError("Усі акаунти BURNED. Потрібна заміна.")

            now = datetime.now(timezone.utc)

            # 1. Повертаємо з кулдауну акаунти, у яких час минув
            for phone in list(self.states):
                if self.states[phone] == AccountState.COOLING_DOWN:
                    if phone not in self.return_at or now >= self.return_at[phone]:
                        self.states[phone] = AccountState.ACTIVE
                        self.return_at.pop(phone, None)
                        await self.save_state(phone)
                        if timer_active:
                            print()  # закриваємо рядок таймера
                            timer_active = False
                        print(f"  ♻️ @{phone} повернувся з кулдауну.")

            # 2. Є активний акаунт — працюємо
            for phone in list(self.states):
                if self.states[phone] == AccountState.ACTIVE:
                    return phone, self.clients[phone]

            # 3. Усі акаунти в кулдауні — показуємо таймер
            cooling = [
                (self.return_at[p], p)
                for p, s in self.states.items()
                if s == AccountState.COOLING_DOWN and p in self.return_at
            ]

            if cooling:
                next_at, next_phone = min(cooling)
                remaining = (next_at - now).total_seconds()
                cooling_count = len(cooling)
                burned_count = sum(1 for s in self.states.values() if s == AccountState.BURNED)

                line = (
                    f"  ⏳ Усі акаунти в кулдауні ({cooling_count} в очікуванні, "
                    f"{burned_count} BURNED). "
                    f"Найближчий @{next_phone} через {self._format_seconds(remaining)}"
                )
                # \r повертає курсор на початок рядка, тому рядок оновлюється на місці
                print(f"\r{line:<120}", end="", flush=True)
                timer_active = True

            await asyncio.sleep(1)

    # --------------------------------------------------------
    # FloodWait
    # --------------------------------------------------------
    async def mark_flood(self, phone, wait_seconds):
        self.flood_count[phone] = self.flood_count.get(phone, 0) + 1
        self.return_at[phone] = datetime.now(timezone.utc) + timedelta(seconds=wait_seconds)
        self.states[phone] = AccountState.COOLING_DOWN
        if self.flood_count[phone] >= 5:
            self.states[phone] = AccountState.BURNED
            print(f"  🔥 @{phone}: BURNED після {self.flood_count[phone]} FloodWait. Потрібна заміна!")
        await self.save_state(phone)

    # --------------------------------------------------------
    # Безпечний запит
    # --------------------------------------------------------
    async def safe_request(self, coro_func, *args, **kwargs):
        phone, client = await self.get_active_client()
        try:
            if FLOODGATE_AVAILABLE:
                await flood_gate.acquire(phone, "resolve")

                async def _wrapped():
                    return await coro_func(client, *args, **kwargs)

                result = await asyncio.wait_for(
                    run_with_flood_wait_retry(_wrapped, operation="resolve", phone=phone),
                    timeout=45.0,
                )
            else:
                result = await asyncio.wait_for(
                    coro_func(client, *args, **kwargs), timeout=45.0,
                )

            self.health[phone]["success"] += 1
            self.adaptive_delay.on_success()
            self.monitor.record()
            await self._log(phone, "found" if result else "not_found")
            return result

        except asyncio.CancelledError:
            raise

        

        except (asyncio.TimeoutError, TimeoutError):
            print(f"  ⏱️ @{phone}: таймаут 45с. Проксі не пропускає resolve.")
            self.adaptive_delay.on_error()
            await self._log(phone, "timeout")
            return None

        except errors.FloodWaitError as e:
            wait_time = e.seconds + random.randint(60, 300)
            print(f"  ⚠️ @{phone}: Telegram просить почекати {e.seconds}с. "
                  f"Переводимо акаунт у кулдаун на {wait_time}с.")
            await self._log(phone, "flood")
            await self.mark_flood(phone, wait_time)
            self.adaptive_delay.on_error()
            return None

        except Exception as e:
            err_str = str(e).lower()
            err_type = type(e).__name__.lower()
            is_rate_limit = (
                "flood" in err_str
                or "ratelimit" in err_type
                or "rate_limited" in err_str
            )

            if is_rate_limit:
                wait_time = 3600
                for attr in ("seconds", "retry_after", "wait_time"):
                    val = getattr(e, attr, None)
                    if val is not None:
                        try:
                            wait_time = int(val)
                            break
                        except (TypeError, ValueError):
                            pass

                await self._log(phone, "flood")

                if wait_time > 14400:
                    print(f"  🔥 @{phone}: FloodWait {wait_time}с (~{wait_time // 3600}г). "
                          f"Це бан на добу — позначаємо як BURNED.")
                    self.states[phone] = AccountState.BURNED
                    self.flood_count[phone] = self.flood_count.get(phone, 0) + 1
                    await self.save_state(phone)
                    return None

                wait_time += random.randint(60, 300)
                print(f"  ⚠️ @{phone}: FloodWait {wait_time}с. Відкладаємо.")
                await self.mark_flood(phone, wait_time)
                self.adaptive_delay.on_error()
                return None

            self.health[phone]["fail"] += 1
            self.adaptive_delay.on_error()
            await self._log(phone, "error")
            raise e
        
       

    # --------------------------------------------------------
    async def close_all(self):
        for client in self.clients.values():
            try:
                await client.disconnect()
            except Exception:
                pass


# ============================================================
# ПЕРЕВІРКА ЮЗЕРНЕЙМУ
# ============================================================
async def check_username_exists(client, username):
    try:
        entity = await client.get_entity(username)
        if hasattr(entity, "first_name"):
            return entity
        return None
    except (errors.UsernameNotOccupiedError, errors.UsernameInvalidError, ValueError):
        return None


# ============================================================
# ГОЛОВНА ФУНКЦІЯ
# ============================================================
async def main():
    pool = PersistentAccountPool(ACCOUNT_SESSIONS, API_ID, API_HASH, proxies=PROXIES)
    found_count = 0
    attempts = 0

    try:
        await pool.initialize()

        count_needed = int(input("Скільки існуючих користувачів потрібно знайти? Введіть число: "))
        if count_needed <= 0:
            print("Будь ласка, введіть додатне число.")
            return

        print(f"Шукаємо {count_needed} користувачів. "
              f"Результати записуються у '{OUTPUT_FILE}' одразу після знаходження.")

        while found_count < count_needed:
            attempts += 1
            candidate = generate_random_username(min_len=5, max_len=12)

            try:
                entity = await pool.safe_request(check_username_exists, candidate)
                if entity:
                    name_parts = []
                    if entity.first_name:
                        name_parts.append(entity.first_name)
                    if entity.last_name:
                        name_parts.append(entity.last_name)
                    full_name = " ".join(name_parts) if name_parts else "(без імені)"

                    with open(OUTPUT_FILE, "a", encoding="utf-8") as f:
                        f.write(f"@{candidate}\n")
                        f.flush()
                        os.fsync(f.fileno())

                    found_count += 1
                    print(f"[{found_count}/{count_needed}] ✅ Знайдено та записано: @{candidate} "
                          f"(Ім'я: {full_name}, ID: {entity.id})")

            except RuntimeError as e:
                print(f"🛑 {e}")
                break
            except Exception as e:
                print(f"❌ Помилка при перевірці @{candidate}: {e}")

            delay = pool.adaptive_delay.get_delay()
            if attempts % 10 == 0:
                print(f"  📊 [Моніторинг] Спроба {attempts}, RPM: {pool.monitor.rpm}, "
                      f"поточна затримка: {delay:.2f}с")
            await asyncio.sleep(delay)

    except ValueError:
        print("Помилка: потрібно ввести ціле число.")
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n⏹️ Зупинено користувачем. Уже знайдені записи збережені у файлі.")
    finally:
        print(f"\n✅ Готово! Знайдено {found_count} за {attempts} спроб.")
        print(f"Результати у файлі '{OUTPUT_FILE}'.")
        await pool.close_all()
        await pool.db.close()


if __name__ == "__main__":
    asyncio.run(main())