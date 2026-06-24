import asyncio
import json
import logging
import random
import time
from typing import Optional, Dict, Any, List

from playwright.async_api import Page

from database import DatabaseManager
from human_behavior import (
    human_scroll,
    human_move_and_click,
    human_hover,
    perform_micro_actions,
)


# ---------------------------------------------------------------------------
# Facebook DOM selectors (may need periodic updates)
# ---------------------------------------------------------------------------
_SELECTORS = {
    "feed": "div[role='feed']",
    "home_page_indicator": "div[role='navigation']",
    "post_button": "a[aria-label='Create a post'], span:has-text('Create a post')",
    "checkpoint_title": "h2:has-text('Checkpoint')",
    "checkpoint_identify": "#checkpointSubmitButton",
}

# How many cookies must be present to consider a session viable
_MIN_SESSION_COOKIES = 3

# Facebook session cookie names (if these exist, session is almost certainly valid)
_SESSION_COOKIE_NAMES = {"c_user", "xs", "fr", "sb"}


# ===================================================================
# HELPERS
# ===================================================================

def _serialise_cookies(cookies: List[Dict[str, Any]]) -> str:
    return json.dumps(cookies)


def _session_is_valid(cookies: List[Dict[str, Any]]) -> bool:
    if len(cookies) < _MIN_SESSION_COOKIES:
        return False
    names = {c.get("name") for c in cookies}
    return bool(names & _SESSION_COOKIE_NAMES)


async def _is_on_home_feed(page: Page) -> bool:
    # Check multiple signals that indicate a logged-in Facebook session
    for sel in (_SELECTORS["home_page_indicator"], _SELECTORS["post_button"], _SELECTORS["feed"]):
        try:
            await page.wait_for_selector(sel, timeout=3000)
            return True
        except Exception:
            continue
    # Fallback: check URL and body text for logged-in indicators
    if "login" in page.url or "checkpoint" in page.url:
        return False
    try:
        text = await page.evaluate("document.body?.innerText?.toLowerCase() || ''")
        if "what's on your mind" in text or "create a post" in text:
            return True
    except Exception:
        pass
    return False


async def _is_checkpoint(page: Page) -> bool:
    if "two_step_verification" in page.url:
        return True
    try:
        if await page.is_visible(_SELECTORS["checkpoint_title"]):
            return True
    except Exception:
        pass
    try:
        if await page.is_visible(_SELECTORS["checkpoint_identify"]):
            return True
    except Exception:
        pass
    return False


async def _extract_and_persist_cookies(
    page: Page,
    db: DatabaseManager,
    account_data: Dict[str, Any],
) -> None:
    cookies = await page.context.cookies()
    serialised = _serialise_cookies(cookies)
    acc_id = account_data.get("id")
    if acc_id is not None:
        db.update_account(acc_id, cookies=serialised)
        db.save_session(acc_id, cookies=serialised, user_agent=await page.evaluate("navigator.userAgent"))


# ===================================================================
# PUBLIC API
# ===================================================================

async def facebook_login(
    page: Page,
    account_data: Dict[str, Any],
    db: Optional[DatabaseManager] = None,
) -> bool:
    """Log into Facebook via direct cookie injection — no typing, no 2FA.

    Strategy
    --------
    1. Parse the stored cookie JSON from the account data.
    2. If valid, inject cookies directly into the browser context
       *before* navigating to Facebook.
    3. Navigate to ``https://facebook.com`` and check for the home
       feed within 10 seconds.
    4. If the feed appears, the session is live — persist fresh
       cookies and return ``True``.
    5. If cookies are missing or expired, mark the account
       ``Cookie_Expired`` and return ``False``.

    Parameters
    ----------
    page
        Playwright ``Page`` (created via ``launch_facebook_browser``).
    account_data
        Account dict with at least ``id`` and ``cookies`` (JSON string).
    db
        Optional ``DatabaseManager`` for persisting status and cookies.

    Returns
    -------
    ``True`` if cookie injection reached the home feed.
    """
    acc_id = account_data.get("id")
    log = logging.getLogger("farm")

    # ── 1.  Parse stored cookies ──────────────────────────────────────
    cookies_raw = account_data.get("cookies")
    if not cookies_raw:
        log.warning("No cookies stored for account id=%s", acc_id)
        if db and acc_id is not None:
            db.update_account(acc_id, status="Cookie_Expired", notes="No cookies in database")
        username = account_data.get("username", "unknown")
        if db:
            db.log_farm_action(account_username=username, status="FAILED", error_message="No cookies stored")
        return False

    try:
        cookies_list = json.loads(cookies_raw)
    except json.JSONDecodeError as exc:
        log.warning("Invalid cookie JSON for account id=%s: %s", acc_id, exc)
        if db and acc_id is not None:
            db.update_account(acc_id, status="Cookie_Expired", notes="Invalid cookie JSON")
        return False

    if not isinstance(cookies_list, list):
        cookies_list = [cookies_list]

    # Remove session-only cookies (no expiry) that Playwright rejects
    cookies_list = [c for c in cookies_list if c.get("name") != "presence"]

    if not _session_is_valid(cookies_list):
        log.warning("Cookie set missing critical session keys (c_user, xs, fr, sb)")
        if db and acc_id is not None:
            db.update_account(acc_id, status="Cookie_Expired", notes="Missing session cookies")
        return False

    # ── 2.  Inject cookies into the browser context ───────────────────
    try:
        await page.context.add_cookies(cookies_list)
        log.info("Injected %d cookies into browser context", len(cookies_list))
    except Exception as exc:
        log.warning("Cookie injection error: %s — attempting navigation anyway", exc)

    # ── 3.  Navigate to Facebook ──────────────────────────────────────
    await page.goto("https://facebook.com", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(1.0, 2.0))

    # ── 4.  Check for home feed (10 second window) ────────────────────
    deadline = time.time() + 10
    while time.time() < deadline:
        if await _is_on_home_feed(page):
            elapsed = time.time() - deadline + 10
            log.info("🎉 [SUCCESS] Cookie Injection worked perfectly! Reached home feed in %.1f s.", elapsed)
            if db and acc_id is not None:
                await _extract_and_persist_cookies(page, db, account_data)
                db.update_account(acc_id, status="Active", notes="Cookie login successful")
            return True
        if await _is_checkpoint(page):
            log.warning("Checkpoint page detected after cookie injection")
            if db and acc_id is not None:
                db.update_account(acc_id, status="Checkpoint", notes="Checkpoint after cookie injection")
            return False
        await asyncio.sleep(0.5)

    # ── 5.  Feed not reached — cookies expired ────────────────────────
    log.warning("Home feed not reached within 10 s — cookies may be expired")
    if db and acc_id is not None:
        db.update_account(acc_id, status="Cookie_Expired", notes="Cookies did not reach home feed")
    return False


async def facebook_warmup_routine(
    page: Page,
    duration_minutes: int = 3,
    db: Optional[DatabaseManager] = None,
    account_data: Optional[Dict[str, Any]] = None,
) -> None:
    """Simulate an organic Facebook browsing session for account warm‑up.

    For the given *duration_minutes*, the bot will:
      * Scroll through the home feed in human-like steps.
      * Pause occasionally to simulate reading posts.
      * Perform micro-actions (hover, mouse wiggles, glance scrolls).
      * Every ~30 seconds, hover over a random post element.
      * Optionally persist a status heartbeat to the database.

    Parameters
    ----------
    page
        Playwright ``Page``, must already be on the Facebook home feed.
    duration_minutes
        How long (in minutes) the warm-up session should last.
    db
        Optional ``DatabaseManager`` for recording activity.
    account_data
        Account dict (required only if *db* is provided).
    """
    end_time = time.time() + duration_minutes * 60
    last_hover_time = 0.0

    if not await _is_on_home_feed(page):
        await page.goto("https://facebook.com", wait_until="domcontentloaded")
        await asyncio.sleep(random.uniform(2.0, 4.0))

    while time.time() < end_time:
        remaining = end_time - time.time()
        if remaining < 5:
            break

        scroll_distance = random.randint(600, 1500)
        await human_scroll(page, direction="down", distance=scroll_distance)
        await perform_micro_actions(page)

        now = time.time()
        if now - last_hover_time > random.uniform(20, 40):
            last_hover_time = now
            try:
                await human_hover(page, "div[role='article']")
            except Exception:
                pass

        if db and account_data and account_data.get("id") is not None:
            db.update_account(account_data["id"], notes=f"Warm-up active at {time.strftime('%Y-%m-%d %H:%M:%S')}")


async def boost_facebook_video_views(
    page: Page,
    video_url: str,
    watch_time_sec: int = 30,
    db: Optional[DatabaseManager] = None,
    account_data: Optional[Dict[str, Any]] = None,
) -> bool:
    """Boost engagement on any Facebook URL (Watch, Reel, Post, Video).

    Handles every Facebook content format:
      - ``/watch/?v=...``       — Facebook Watch
      - ``/reel/...``            — Reels
      - ``/videos/...``          — Video posts
      - ``/posts/...``           — Text / image posts
      - ``/share/...``           — Shared posts / reels

    The bot navigates to the exact *video_url*, waits for the network to
    settle, ensures video playback if a ``<video>`` element is present,
    and then simulates an organic viewer for the full *watch_time_sec*.

    Returns ``True`` if at least 80 % of the watch time was achieved.
    """
    username = (account_data or {}).get("username", "unknown")
    achieved = 0
    log = logging.getLogger("farm")

    try:
        # ── 1.  Navigate to the target URL ────────────────────────────
        log.info("Navigating to %s ...", video_url)
        await page.goto(video_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(random.uniform(1.0, 2.0))

        # ── 2.  Detect and play video content ─────────────────────────
        video_selectors = [
            "video",
            "div[data-pagelet='WatchVideoPlayer'] video",
            "div[role='article'] video",
            "div[data-video-player] video",
            "div[data-pagelet='Reel'] video",
        ]
        video_found = False
        for sel in video_selectors:
            try:
                await page.wait_for_selector(sel, timeout=4000)
                video_found = True
                break
            except Exception:
                continue

        if video_found:
            log.info("Video element detected — ensuring playback ...")
            try:
                player = await page.query_selector("video")
                if player:
                    is_paused = await page.evaluate(
                        "() => document.querySelector('video')?.paused ?? true"
                    )
                    if is_paused:
                        # Try clicking the video itself first
                        await player.click()
                        await asyncio.sleep(random.uniform(0.5, 1.5))
                        is_paused = await page.evaluate(
                            "() => document.querySelector('video')?.paused ?? true"
                        )
                    if is_paused:
                        # Try common play overlay buttons
                        play_btns = [
                            "div[aria-label='Play']",
                            "button[aria-label='Play']",
                            "div[data-pagelet='WatchPlayer'] div[role='button']",
                            "div[class*='play'] div[role='button']",
                        ]
                        for btn_sel in play_btns:
                            try:
                                btn = await page.query_selector(btn_sel)
                                if btn:
                                    await btn.click()
                                    await asyncio.sleep(random.uniform(0.5, 1.5))
                                    break
                            except Exception:
                                continue
            except Exception:
                pass
        else:
            log.info("No video element detected — treating as text/image post.")

        # ── 3.  Engagement retention loop ────────────────────────────
        elapsed = 0.0
        start = time.time()
        last_micro_time = 0.0
        last_scroll_time = 0.0
        last_hover_time = 0.0

        while elapsed < watch_time_sec:
            elapsed = time.time() - start
            remaining = watch_time_sec - elapsed
            if remaining < 1:
                break

            now = time.time()

            # Micro-actions every 3–7 seconds
            if now - last_micro_time > random.uniform(3, 7):
                last_micro_time = now
                await perform_micro_actions(page)

            # Small scroll nudges around the post area every 12–20 s
            if now - last_scroll_time > random.uniform(12, 20):
                last_scroll_time = now
                nudge = random.randint(30, 100)
                await page.evaluate(f"window.scrollBy(0, {nudge})")
                await asyncio.sleep(random.uniform(0.2, 0.5))
                await page.evaluate(f"window.scrollBy(0, {-nudge})")

            # Periodic hover over content every 15–30 s
            if now - last_hover_time > random.uniform(15, 30):
                last_hover_time = now
                try:
                    await human_hover(page, "div[role='article'], div[data-pagelet='Reel'], video")
                except Exception:
                    pass

            if db and account_data and account_data.get("id") is not None:
                if int(elapsed) % 10 == 0:
                    db.update_account(
                        account_data["id"],
                        notes=f"Watching: {int(elapsed)}/{watch_time_sec}s on {video_url[:50]}",
                    )

            await asyncio.sleep(random.uniform(0.5, 1.5))

        achieved = int(min(elapsed, watch_time_sec))

        if db and account_data and account_data.get("id") is not None:
            db.update_account(
                account_data["id"],
                notes=f"View completed: {video_url} ({watch_time_sec}s)",
            )

        # ── 4.  Telemetry: SUCCESS ────────────────────────────────────
        if db and achieved >= watch_time_sec * 0.8:
            db.log_farm_action(
                account_username=username,
                video_url=video_url,
                watch_time_achieved=achieved,
                status="SUCCESS",
            )
            return True

        return False

    except Exception as exc:
        log.error("View boost failed: %s", exc)
        if db:
            db.log_farm_action(
                account_username=username,
                video_url=video_url,
                watch_time_achieved=achieved,
                status="FAILED",
                error_message=str(exc),
            )
        raise
