"""Configuration loader — reads from environment variables and .env file.

All hardcoded parameters from ``main.py`` are externalised here.
Create a ``.env`` file in the project root to override defaults:

.. code:: ini

    FARM_MAX_CONCURRENT=3
    FARM_TARGET_URL=https://www.facebook.com/watch/?v=123
    FARM_WATCH_TIME_SEC=30
    FARM_WARMUP_MINUTES=2
    FARM_TOTAL_ACCOUNTS=5
    FARM_ENCRYPTION_KEY=my-secret-key
"""

import os
import logging

log = logging.getLogger("farm.config")


def _load_dotenv(path: str = ".env") -> None:
    """Load key=value pairs from a .env file into the environment."""
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip("\"'")
                if key and not os.environ.get(key):
                    os.environ[key] = val
    except Exception as exc:
        log.warning("Failed to load .env file (%s): %s", path, exc)


class FarmConfig:
    """Immutable config container populated from the environment."""

    def __init__(self):
        _load_dotenv()

        self.max_concurrent_bots: int = int(os.environ.get("FARM_MAX_CONCURRENT", "7"))
        self.target_video_url: str = os.environ.get(
            "FARM_TARGET_URL",
            "https://www.facebook.com/watch/?v=123456789",
        )
        self.watch_time_sec: int = int(os.environ.get("FARM_WATCH_TIME_SEC", "30"))
        self.warmup_minutes: int = int(os.environ.get("FARM_WARMUP_MINUTES", "2"))
        self.total_accounts: int = int(os.environ.get("FARM_TOTAL_ACCOUNTS", "5"))

        self.target_view_count: int = int(os.environ.get("FARM_TARGET_VIEW_COUNT", "0"))
        self._starting_views: int = 0  # set at runtime by main()
        # ── Cloud migration notice ────────────────────────────────────
        # For farms scaling past 20 concurrent browsers or thousands of
        # views, migrate farm-system/ to a dedicated Cloud VPS (16GB+ RAM)
        # to protect local hardware from overheating. Recommended:
        # DigitalOcean / Vultr / Hetzner.

        # Stagger range (seconds)
        self.stagger_min: int = int(os.environ.get("FARM_STAGGER_MIN", "5"))
        self.stagger_max: int = int(os.environ.get("FARM_STAGGER_MAX", "15"))

        # Validate
        if self.max_concurrent_bots < 1:
            log.warning("FARM_MAX_CONCURRENT must be >= 1, reset to 1")
            self.max_concurrent_bots = 1
        if self.watch_time_sec < 10:
            log.warning("FARM_WATCH_TIME_SEC too low (%d), reset to 10", self.watch_time_sec)
            self.watch_time_sec = 10

    def __repr__(self) -> str:
        return (
            f"FarmConfig(concurrent={self.max_concurrent_bots}, "
            f"accounts={self.total_accounts}, "
            f"target_views={self.target_view_count}, "
            f"watch={self.watch_time_sec}s, "
            f"warmup={self.warmup_minutes}m, "
            f"stagger={self.stagger_min}-{self.stagger_max}s)"
        )
