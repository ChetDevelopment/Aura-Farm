"""
test_login_fix.py  —  Standalone execution test for the Cambodia timezone fix.

Launches a real headed Chromium browser, logs into Facebook with the
updated stealth profile (Asia/Phnom_Penh timezone + geolocation),
and reports whether the feed was reached.
"""

import asyncio
import io
import logging
import sys

# Force UTF-8 on Windows so emoji and Unicode print cleanly
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from database import DatabaseManager
from stealth_browser import launch_facebook_browser, ProxyDeadException
from farm_operations import facebook_login

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("test_login")


async def main() -> None:
    print("=" * 65)
    print("  TEST: Facebook Login with Cambodia Stealth Profile")
    print("=" * 65)

    # ------------------------------------------------------------------
    # 1.  Database — seed a test account if none exists
    # ------------------------------------------------------------------
    db = DatabaseManager("farm.db")

    # ── Look for ANY Facebook account (any status) ────────────────────
    all_fb = db.list_accounts(platform="facebook")

    if not all_fb:
        print("\n--- No Facebook accounts found — creating a placeholder ---")
        print("  [INFO] Edit the username/password below before running.")
        pid = db.add_proxy("127.0.0.1", 8080, proxy_type="Residential")
        aid = db.add_account(
            username="my_real_username",
            password="my_real_password",
            email="placeholder@farm.local",
            platform="facebook",
            status="Warm-up",
            proxy_id=pid,
        )
        db.assign_proxy_to_account(pid, aid)
        account = db.get_account(aid)
        print(f"  Created placeholder account id={aid}")
        print("  !!  You MUST edit test_login_fix.py and replace")
        print("     'my_real_username' / 'my_real_password' with your")
        print("     real Facebook credentials before this will work.\n")
    else:
        account = all_fb[0]
        print(f"\n  Found account: id={account.id}  user={account.username}  "
              f"status={account.status}  proxy_id={account.proxy_id}")

    # Skip proxy check for loopback / invalid proxies — use direct connection
    if account.proxy_id is not None:
        p = db.get_proxy(account.proxy_id)
        if p and p.ip in ("127.0.0.1", "localhost", "0.0.0.0"):
            print(f"  Proxy {p.ip}:{p.port} is loopback — removing, will use direct connection")
            db.update_account(account.id, proxy_id=None)
            db.update_proxy(account.proxy_id, assigned_account_id=None)
            account = db.get_account(account.id)

    # ------------------------------------------------------------------
    # 2.  Forcibly reset status to 'Active'
    # ------------------------------------------------------------------
    print(f"\n--- Resetting account {account.id} ({account.username}) to Active ---")
    db.update_account(account.id, status="Active", notes="Test run — Cambodia profile")
    # Re-fetch to get the updated object
    account = db.get_account(account.id)
    print(f"  Status now: {account.status}")

    # Build the dict the browser expects (with proxy fields)
    acc_dict = account.__dict__.copy()
    proxy = db.get_proxy(account.proxy_id) if account.proxy_id else None
    if proxy:
        acc_dict["proxy_ip"] = proxy.ip
        acc_dict["proxy_port"] = proxy.port
        acc_dict["proxy_username"] = proxy.username
        acc_dict["proxy_password"] = proxy.password
        acc_dict["proxy_type"] = proxy.proxy_type

    # Mask sensitive fields for display
    safe = dict(acc_dict)
    if safe.get("password"):
        safe["password"] = safe["password"][:3] + "****"
    if safe.get("two_factor_secret"):
        secret = safe["two_factor_secret"]
        safe["two_factor_secret"] = secret[:4] + "****" if len(secret) > 8 else "****"
    print(f"\n  Account config: id={safe['id']}  user={safe['username']}  "
          f"proxy={safe.get('proxy_ip', 'none')}  "
          f"2FA={'YES' if acc_dict.get('two_factor_secret') else 'NO'}")

    # ------------------------------------------------------------------
    # 3.  Launch browser (headed) and log in
    # ------------------------------------------------------------------
    context = None
    success = False

    try:
        print("\n--- Launching stealth browser (headed) ---")
        context, page = await launch_facebook_browser(
            acc_dict,
            headless=False,
        )
        print("  [OK] Browser launched — context created")

        print("\n--- Executing facebook_login ---")
        logged_in = await facebook_login(page, acc_dict, db=db)

        if logged_in:
            print("\n" + "=" * 65)
            print("  🎉 [SUCCESS] The bot bypassed Facebook detection")
            print("  and reached the home feed!")
            print("=" * 65)
            success = True
        else:
            final_url = page.url
            final_title = await page.title()
            print("\n" + "=" * 65)
            print("  ❌ [FAILURE] Login did not reach the home feed.")
            print(f"  Final URL: {final_url}")
            print(f"  Page title: {final_title}")
            print("  Checkpoint or credential issue — inspect the browser.")
            print("=" * 65)

    except ProxyDeadException as exc:
        print(f"\n  [PROXY DEAD] {exc}")
        print("  Check your proxy configuration and try again.")

    except Exception as exc:
        print(f"\n  [EXCEPTION] {type(exc).__name__}: {exc}")
        import traceback
        traceback.print_exc()

    finally:
        # ------------------------------------------------------------------
        # 4.  Inspection window + cleanup
        # ------------------------------------------------------------------
        print("\n--- Inspection window — 10 seconds ---")
        print("  The browser will stay open so you can inspect it.")
        await asyncio.sleep(10)

        if context:
            print("\n--- Closing browser ---")
            try:
                await context.close()
                print("  [OK] Context closed")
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
    print("\n" + "=" * 65)
    if success:
        print("  ✅ TEST PASSED — Cambodia stealth profile is working.")
    else:
        print("  ❌ TEST FAILED — Review the logs and browser state above.")
    print("=" * 65)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    asyncio.run(main())
