"""
Фільтр «тільки по Україні».

Користувач приймається, якщо ХОЧА Б ОДИН метод підтверджує Україну
(каскадна перевірка — якщо один не зміг визначити, пробуємо наступний):

  1. lang_code у entity          (мова інтерфейсу, напр. "uk"/"ua")
  2. get_full_user().user.lang   (додатковий запит, якщо в entity немає мови)
  3. телефонний код              (+380 у entity.phone або повного профілю)
  4. кириличні літери в імені    (наявність українських літер)

Повертає результат у вигляді dataclass UAFilterResult з деталями,
який метод спрацював і чому юзер був відкинутий.
"""
from dataclasses import dataclass
from typing import Optional

from telethon import errors

# --- коди мови, які трактуємо як «українські» ---
UK_LANG_CODES = {"uk", "ua", "uk-ua", "ukr"}

# --- українські літери (включно з характерними для мови) ---
# і, ї, ґ, а також базова кирилиця з перевіркою на «типове» українське письмо
UKRAINE_CHARS = set("іїєґІЇЄҐ")
# загальна кирилиця (для м'якшого детекту, якщо хочемо лише кирилицю)
CYRILLIC_CHARS = set("абвгґдеєжзиіїйклмнопрстуфхцчшщьюяёіѐ")


@dataclass
class UAFilterResult:
    """Результат фільтрації одного користувача."""
    is_ukrainian: bool
    reason: str = ""            # який метод спрацював / чому відкинуто
    method: str = ""            # назва методу
    details: Optional[dict] = None


def _is_uk_lang(lang: Optional[str]) -> bool:
    """Перевіряє чи мовний код відповідає Україні."""
    if not lang:
        return False
    return str(lang).strip().lower() in UK_LANG_CODES


def _has_ukrainian_letters(name: Optional[str]) -> bool:
    """Чи є в імені хоча б одна українська літера (і ї є ґ і великі)."""
    if not name:
        return False
    return bool(UKRAINE_CHARS & set(name))


def _has_cyrillic(name: Optional[str]) -> bool:
    """Чи є у імені кириличні літери (м'якший детект)."""
    if not name:
        return False
    return bool(CYRILLIC_CHARS & set(name))


def _phone_is_ukraine(phone: Optional[str]) -> bool:
    """Телефонний код України: +380..."""
    if not phone:
        return False
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    # прибираємо Country calling code 380
    return digits.startswith("380")


async def _full_user_lang(client, entity) -> Optional[str]:
    """Намагаємось дістати мову через повний профіль (для User)."""
    try:
        full = await client.get_full_user(entity)
    except Exception:
        return None
    # повний профіль може містити різні поля залежно від версії
    for attr in ("lang", "user.lang", "user.language"):
        val = getattr(full, attr, None)
        if val:
            return val
    # фолбек: user.user (вкладений)
    user = getattr(full, "user", None)
    if user is not None:
        return getattr(user, "lang", None)
    return None


async def _full_user_phone(client, entity) -> Optional[str]:
    """Телефон із повного профілю (якщо доступний)."""
    try:
        full = await client.get_full_user(entity)
    except Exception:
        return None
    for attr in ("phone", "user.phone"):
        val = getattr(full, attr, None)
        if val:
            return val
    user = getattr(full, "user", None)
    if user is not None:
        return getattr(user, "phone", None)
    return None


async def filter_ukrainian(client, entity) -> UAFilterResult:
    """
    Каскадна перевірка: чи є користувач українцем.
    `entity` — об'єкт, повернутий з get_entity(username) (User або Channel).
    """
    # Збираємо ім'я для кириличних перевірок
    first = getattr(entity, "first_name", None)
    last = getattr(entity, "last_name", None)
    full_name = " ".join(p for p in (first, last) if p)

    # --- Метод 1: lang_code у entity ---
    lang_code = getattr(entity, "lang_code", None)
    if _is_uk_lang(lang_code):
        return UAFilterResult(True, method="lang_code", reason=f"lang_code={lang_code!r}",
                              details={"lang_code": lang_code})

    # --- Метод 3: телефонний код у entity ---
    phone = getattr(entity, "phone", None)
    if _phone_is_ukraine(phone):
        return UAFilterResult(True, method="phone", reason=f"phone={phone!r}",
                              details={"phone": phone})

    # --- Додатковий запит повного профілю (тільки для User) ---
    is_user = type(entity).__name__ == "User"
    if is_user:
        # --- Метод 2: мова через get_full_user ---
        full_lang = await _full_user_lang(client, entity)
        if _is_uk_lang(full_lang):
            return UAFilterResult(True, method="full_user_lang",
                                   reason=f"lang={full_lang!r}", details={"lang": full_lang})

        # --- Метод 3b: телефон через get_full_user ---
        full_phone = await _full_user_phone(client, entity)
        if _phone_is_ukraine(full_phone):
            return UAFilterResult(True, method="full_user_phone",
                                   reason=f"phone={full_phone!r}", details={"phone": full_phone})

    # --- Метод 4: кириличні літери в імені ---
    if _has_ukrainian_letters(full_name):
        return UAFilterResult(True, method="ukrainian_letters",
                              reason=f"українські літери в імені: {full_name!r}",
                              details={"name": full_name})

    # --- М'якший фолбек: будь-яка кирилиця ---
    if _has_cyrillic(full_name):
        return UAFilterResult(True, method="cyrillic",
                              reason=f"кирилиця в імені: {full_name!r}",
                              details={"name": full_name})

    return UAFilterResult(
        False,
        method="none",
        reason="жоден метод не підтвердив Україну",
        details={"name": full_name, "lang_code": lang_code, "phone": phone},
    )