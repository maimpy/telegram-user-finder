import asyncio
import os

from config import (
    API_ID,
    API_HASH,
    ACCOUNT_SESSIONS,
    PROXIES_FILE,
    PROXY_PROTOCOL,
    OUTPUT_FILE,
)
from proxy import load_proxies_from_file, assign_proxies_to_sessions
from accounts import PersistentAccountPool
from scanner import generate_random_username, check_username_exists

# Завантажуємо проксі один раз на старті
PROXIES = assign_proxies_to_sessions(
    load_proxies_from_file(filepath=PROXIES_FILE, proxy_type=PROXY_PROTOCOL),
    ACCOUNT_SESSIONS,
)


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

                    # Зберігаємо знайденого користувача у БД (таблиця found_users)
                    try:
                        await pool.db.save_found_user(candidate)
                    except Exception as e:
                        print(f"⚠️ Не вдалося зберегти @{candidate} у found_users: {e}")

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