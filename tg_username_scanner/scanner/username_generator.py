import random
import string


def generate_random_username(min_len=5, max_len=10):
    length = random.randint(min_len, min(max_len, 32))
    first_char = random.choice(string.ascii_lowercase)
    other_chars = string.ascii_lowercase + string.digits + "_"
    rest = "".join(random.choice(other_chars) for _ in range(length - 1))
    return first_char + rest