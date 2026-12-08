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

flood_gate = None
if FLOODGATE_AVAILABLE:
    flood_gate = TelegramRateLimitGate(
        category_limits={
            "resolve": RateLimitSpec(max_calls=100, window_sec=3600.0),
            "default": RateLimitSpec(max_calls=200, window_sec=3600.0),
        }
    )