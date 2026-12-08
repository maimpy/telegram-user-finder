from enum import Enum


class AccountState(Enum):
    ACTIVE = "active"
    COOLING_DOWN = "cooling"
    WARMUP = "warmup"
    BURNED = "burned"