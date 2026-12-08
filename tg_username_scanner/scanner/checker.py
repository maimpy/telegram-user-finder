from telethon import errors


async def check_username_exists(client, username):
    try:
        entity = await client.get_entity(username)
        if hasattr(entity, "first_name"):
            return entity
        return None
    except (errors.UsernameNotOccupiedError, errors.UsernameInvalidError, ValueError):
        return None