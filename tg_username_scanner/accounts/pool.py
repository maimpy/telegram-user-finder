import asyncio
import random
from datetime import datetime, timedelta, timezone

from telethon import TelegramClient, errors, connection

from db import Database
from .state import AccountState
from .rate_control import AdaptiveDelay, RateMonitor
from .floodgate import FLOODGATE_AVAILABLE, flood_gate

if FLOODGATE_AVAILABLE:
    from telethon_floodgate import run_with_flood_wait_retry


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