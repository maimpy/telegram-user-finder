from telethon import errors

from .ua_filter import filter_ukrainian


async def check_username_exists(client, username, ua_only=True):
    """
    Перевіряє, чи існує юзернейм, і (за замовчуванням) — чи це українець.

    ua_only=True  → приймаємо лише українських користувачів (фільтр UA).
    ua_only=False → приймаємо будь-якого існуючого користувача.
    """
    try:
        entity = await client.get_entity(username)
    except (errors.UsernameNotOccupiedError, errors.UsernameInvalidError, ValueError):
        return None

    # Має бути User або Channel із ім'ям
    if not hasattr(entity, "first_name") and not hasattr(entity, "title"):
        return None

    if ua_only:
        result = await filter_ukrainian(client, entity)
        if not result.is_ukrainian:
            return None

    return entity
