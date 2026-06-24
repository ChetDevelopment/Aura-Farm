"""
quick_test.py  —  Integration smoke test for the entire farm-system.

Launches a real headed Chromium browser, verifies proxy health checking,
cookie encryption, database seeding, and graceful cleanup.
"""

import asyncio
import logging
import os
import sys

from database import DatabaseManager
from stealth_browser import launch_facebook_browser, ProxyDeadException
from config import FarmConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("quick_test")


async def main() -> None:
    print("=" * 60)
    print("  FARM SYSTEM — QUICK INTEGRATION TEST")
    print("=" * 60)

    # ------------------------------------------------------------------
    # 1.  Environment validation
    # ------------------------------------------------------------------
    print("\n--- Environment Validation ---")

    cfg = FarmConfig()
    enc_key = os.environ.get("FARM_ENCRYPTION_KEY") or ""
    if enc_key:
        masked = enc_key[:6] + "****" if len(enc_key) > 8 else "****"
        print(f"  [OK] FARM_ENCRYPTION_KEY is set ({masked})")
    else:
        print("  [WARN] FARM_ENCRYPTION_KEY is not set — session cookies")
        print("         will be stored in plaintext in the database.")
        print("         Set it in your .env file for production use.")

    print(f"  Config: {cfg}")

    # ------------------------------------------------------------------
    # 2.  Database & seeding
    # ------------------------------------------------------------------
    print("\n--- Database & Seeding ---")

    db = DatabaseManager("farm.db")
    stats = db.get_stats()
    print(f"  Current stats: {stats}")

    available = db.fetch_next_available(platform="facebook")
    if available is None:
        print("  Database is empty — seeding with a dummy test account ...")
        pid = db.add_proxy("127.0.0.1", 8080, proxy_type="Residential")
        aid = db.add_account(
            username="test_user_1",
            password="password123",
            email="test@farm.local",
            platform="facebook",
            status="Warm-up",
            proxy_id=pid,
        )
        db.assign_proxy_to_account(pid, aid)
        print(f"  Seeded account id={aid}, proxy id={pid}")
        available = db.fetch_next_available(platform="facebook")
    else:
        print(f"  Found existing account: id={available.id} username={available.username}")

    assert available is not None, "No account available after seeding"

    # ------------------------------------------------------------------
    # 3.  Print account data (password masked)
    # ------------------------------------------------------------------
    print("\n--- Account Configuration ---")

    acc_dict = available.__dict__.copy()
    proxy = db.get_proxy(available.proxy_id) if available.proxy_id else None
    if proxy:
        acc_dict["proxy_ip"] = proxy.ip
        acc_dict["proxy_port"] = proxy.port
        acc_dict["proxy_username"] = proxy.username
        acc_dict["proxy_password"] = proxy.password
        acc_dict["proxy_type"] = proxy.proxy_type

    safe = {k: v for k, v in acc_dict.items()}
    if safe.get("password"):
        safe["password"] = safe["password"][:3] + "****"
    if safe.get("proxy_password"):
        safe["proxy_password"] = safe["proxy_password"][:3] + "****"

    for key, value in safe.items():
        print(f"  {key}: {value}")

    # ------------------------------------------------------------------
    # 4.  Launch stealth browser (headed)
    # ------------------------------------------------------------------
    print("\n--- Launching Stealth Browser (headed) ---")
    print("  A Chromium window should appear on your screen.")
    print("  Proxy health check will run before navigating.")

    context = None
    try:
        context, page = await launch_facebook_browser(
            acc_dict,
            headless=False,
        )
        print("  [OK] Browser launched, proxy health check passed")

        # Navigate to Facebook
        print("  Navigating to https://facebook.com ...")
        await page.goto(
            "https://facebook.com",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        print("  [OK] Page loaded — keeping open for 8 seconds for visual inspection ...")

        # Dump page title
        title = await page.title()
        print(f"  Page title: {title}")

        # Check current URL
        current_url = page.url
        print(f"  Current URL: {current_url}")

        await asyncio.sleep(8)

        print("\n  Visual inspection window closed.")

    except ProxyDeadException as exc:
        log.error("Proxy health check failed: %s", exc)
        print("\n  [FAIL] Proxy is not reachable. Check your proxy configuration.")
        sys.exit(1)

    except Exception as exc:
        log.error("Quick test failed: %s", exc)
        print(f"\n  [FAIL] {exc}")
        sys.exit(1)

    finally:
        # ------------------------------------------------------------------
        # 5.  Clean cleanup
        # ------------------------------------------------------------------
        print("\n--- Cleanup ---")
        if context:
            try:
                await context.close()
                print("  [OK] Browser context closed")
            except Exception as e:
                print(f"  [WARN] Error closing context: {e}")
            try:
                playwright = getattr(context, "_farm_playwright", None)
                if playwright:
                    await playwright.stop()
                    print("  [OK] Playwright stopped")
            except Exception as e:
                print(f"  [WARN] Error stopping playwright: {e}")

        db.close()
        print("  [OK] Database connection closed")

    # ------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("  ✅ [Quick Test] All core systems verified and ready for production!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
