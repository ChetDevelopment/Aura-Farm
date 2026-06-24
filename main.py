"""
farm-system  ─  Multi-Bot Orchestrator

Launches N concurrent Facebook bot workers, each with its own persistent
stealth browser profile, proxy, and session.  Workers safely yield to the
semaphore so that CPU / RAM never exceed ``max_concurrent_bots``.

Configuration is read from environment variables / ``.env`` file
(see :mod:`config`).
"""

import asyncio
import logging
import os
import random
import signal
import sys
import time
import traceback
from typing import Optional

from database import DatabaseManager
from stealth_browser import launch_facebook_browser, ProxyDeadException
from human_behavior import perform_micro_actions
from farm_operations import facebook_login, facebook_warmup_routine, boost_facebook_video_views
from config import FarmConfig

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("farm")


# ===================================================================
# Bot Worker
# ===================================================================

async def run_bot_worker(
    semaphore: asyncio.Semaphore,
    db: DatabaseManager,
    cfg: FarmConfig,
    worker_index: int,
) -> None:
    """Acquire the semaphore, claim one account, and boost views.

    The worker logs in once, then loops the boost operation until the
    target view count is reached or the account hits an error.

    Pipeline
    --------
    1. Staggered start → fetch an account.
    2. Launch stealth browser + login.
    3. Warm up the feed once.
    4. Loop: boost target video → check target → repeat if needed.
    5. Close browser cleanly.
    """
    async with semaphore:
        stagger = random.uniform(cfg.stagger_min, cfg.stagger_max)
        log.debug("Worker %d staggering %.1f s", worker_index, stagger)
        await asyncio.sleep(stagger)

        target = cfg.target_view_count
        starting_views = getattr(cfg, "_starting_views", 0)

        # ── Use shared account (all workers use account id=1) ────────────
        account = db.get_account(1)
        if account is None:
            log.warning("Account id=1 not found — worker %d exiting", worker_index)
            return

        acc_dict = account.__dict__.copy()
        proxy = db.get_proxy(account.proxy_id) if account.proxy_id else None
        if proxy:
            acc_dict.update(proxy_ip=proxy.ip, proxy_port=proxy.port,
                            proxy_username=proxy.username, proxy_password=proxy.password,
                            proxy_type=proxy.proxy_type)
        log.info("Worker %d using  %s  (id=%s)", worker_index, account.username, account.id)

        context = None
        try:
            context, page = await launch_facebook_browser(acc_dict)
            log.info("Worker %d — logging in %s ...", worker_index, account.username)
            logged_in = await facebook_login(page, acc_dict, db=db)
            if not logged_in:
                log.warning("Worker %d — %s login failed", worker_index, account.username)
                db.update_account(account.id, status="Suspended", notes="Login failed")
                return

            if cfg.warmup_minutes > 0:
                await facebook_warmup_routine(page, duration_minutes=cfg.warmup_minutes, db=db, account_data=acc_dict)

            # ── Loop: boost until target reached ───────────────────────────
            while True:
                views_this_run = db.get_total_successful_views() - starting_views
                if target > 0 and views_this_run >= target:
                    log.info("Worker %d — target of %d views reached, stopping", worker_index, target)
                    break

                log.info(
                    "Worker %d — boost # (run_views=%d, target=%s)  %s",
                    worker_index, views_this_run, target if target > 0 else "∞", cfg.target_video_url,
                )
                await boost_facebook_video_views(
                    page, cfg.target_video_url,
                    watch_time_sec=cfg.watch_time_sec,
                    db=db, account_data=acc_dict,
                )

            db.update_account(account.id, status="Active")
            log.info("Worker %d — done, %s marked Active", worker_index, account.username)

        except asyncio.CancelledError:
            log.warning("Worker %d — %s was cancelled, cleaning up ...", worker_index, account.username)
            raise

        except ProxyDeadException as exc:
            log.error(
                "Worker %d — proxy dead for %s: %s",
                worker_index, account.username, exc,
            )
            db.update_account(account.id, status="Suspended", notes=f"Proxy dead: {exc}")
            db.log_farm_action(
                account_username=account.username,
                video_url=cfg.target_video_url,
                status="FAILED",
                error_message=f"Proxy dead: {exc}",
            )

        except Exception as exc:
            log.error(
                "Worker %d — failed  account=%s  error=%s\n%s",
                worker_index, account.username, exc, traceback.format_exc(),
            )
            try:
                db.update_account(account.id, status="Suspended", notes=f"Error: {exc}")
            except Exception:
                pass
            try:
                db.log_farm_action(
                    account_username=account.username,
                    video_url=cfg.target_video_url,
                    status="FAILED",
                    error_message=f"{type(exc).__name__}: {exc}",
                )
            except Exception:
                pass

        finally:
            if context:
                try:
                    await context.close()
                    log.info("Worker %d — context closed for %s", worker_index, account.username)
                except Exception:
                    pass
                try:
                    playwright = getattr(context, "_farm_playwright", None)
                    if playwright:
                        await playwright.stop()
                except Exception:
                    pass


# ===================================================================
# Entry point
# ===================================================================

async def main() -> None:
    """Orchestrate the entire account farm.

    Configuration is loaded from the environment (see :class:`FarmConfig`).
    """
    cfg = FarmConfig()
    log.info("Starting farm — %s", cfg)

    # ── Initialise database ───────────────────────────────────────────
    db = DatabaseManager("farm.db")
    stats = db.get_stats()
    log.info(
        "Farm stats — total=%d  active=%d  warm-up=%d  suspended=%d  proxies=%d",
        stats["total_accounts"],
        stats["active"],
        stats["warm_up"],
        stats["suspended"],
        stats["total_proxies"],
    )

    # ── Spawn N concurrent workers (all share account id=1) ──────────
    target = cfg.target_view_count
    num_workers = cfg.max_concurrent_bots

    log.info(
        "Launching farm — workers=%d  concurrent=%d  target_views=%d  url=%s",
        num_workers, cfg.max_concurrent_bots, target, cfg.target_video_url,
    )

    starting_views = db.get_total_successful_views()
    cfg._starting_views = starting_views

    semaphore = asyncio.Semaphore(max(1, num_workers))
    tasks = [
        asyncio.create_task(
            run_bot_worker(semaphore, db, cfg, worker_index=i),
            name=f"bot-{i}",
        )
        for i in range(num_workers)
    ]

    # ── Monitor running workers and check target progress ─────────────
    try:
        if tasks:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                views_this_run = db.get_total_successful_views() - starting_views
                if target > 0:
                    log.info("Progress: %d / %d views this run", views_this_run, target)
                    if views_this_run >= target:
                        log.info("Target achieved — cancelling remaining workers")
                        for t in pending:
                            t.cancel()
                        await asyncio.gather(*pending, return_exceptions=True)
                        break
    except asyncio.CancelledError:
        log.warning("Shutdown signal received — cancelling %d workers ...", len(tasks))
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        log.info("All workers shut down")
        raise

    final_views = db.get_total_successful_views()
    log.info(
        "Farm run complete — %d views delivered (target was %s)  stats=%s",
        final_views, target if target > 0 else "∞", db.get_stats(),
    )


# ===================================================================
# CLI entry
# ===================================================================

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Farm interrupted by user")
        sys.exit(0)
    except asyncio.CancelledError:
        pass
