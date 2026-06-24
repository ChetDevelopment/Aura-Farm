import json
import os
import random
import tempfile
import logging
from typing import Optional, Dict, Any, Tuple

from playwright.async_api import async_playwright, BrowserContext, Page

log = logging.getLogger("farm.stealth")


# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------
class ProxyDeadException(Exception):
    """Raised when the proxy fails the connectivity health check."""


# ---------------------------------------------------------------------------
# Realistic User-Agent pool (modern Windows 10/11 + Chrome)
# ---------------------------------------------------------------------------
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
]

# ---------------------------------------------------------------------------
# Viewport presets (16:9 / 16:10 ratios that real users actually use)
# ---------------------------------------------------------------------------
_VIEWPORTS = [
    {"width": 1280, "height": 720},
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1600, "height": 900},
    {"width": 1920, "height": 1080},
]

# ---------------------------------------------------------------------------
# Chrome args that reduce bot-likeness + resource usage
# ---------------------------------------------------------------------------
_CHROME_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-features=IsolateOrigins,site-per-process",
    "--no-sandbox",
    "--disable-infobars",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-field-trial-config",
    "--disable-background-networking",
    "--disable-client-side-phishing-detection",
    "--disable-default-apps",
    "--disable-hang-monitor",
    "--disable-prompt-on-repost",
    "--disable-sync",
    "--metrics-recording-only",
    "--no-first-run",
    "--mute-audio",
    "--hide-scrollbars",
    "--disable-component-update",
    "--disable-breakpad",
    "--disable-gpu",
    "--disable-software-rasterizer",
    "--disable-dev-shm-usage",
    "--disable-extensions",
    "--disable-accelerated-2d-canvas",
]

# Resource types to block (saves 50%+ bandwidth/CPU)
_BLOCKED_RESOURCE_TYPES = {"image", "font", "stylesheet", "media"}
# Domains allowed to deliver media (video playback)
_ALLOWED_MEDIA_DOMAINS = {".facebook.com", ".fbcdn.net", ".cdninstagram.com"}

# ---------------------------------------------------------------------------
# Directories for persistent browser profiles
# ---------------------------------------------------------------------------
_PROFILES_DIR = os.path.join(os.path.dirname(__file__), "profiles")


def _random_user_agent() -> str:
    return random.choice(_USER_AGENTS)


def _random_viewport() -> Dict[str, int]:
    return random.choice(_VIEWPORTS)


def _parse_account_data(account: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": account.get("id"),
        "username": account.get("username", ""),
        "password": account.get("password", ""),
        "email": account.get("email", ""),
        "platform": account.get("platform", ""),
        "status": account.get("status", "Warm-up"),
        "proxy_id": account.get("proxy_id"),
        "cookies": account.get("cookies"),
        "notes": account.get("notes"),
        "proxy_ip": account.get("proxy_ip"),
        "proxy_port": account.get("proxy_port"),
        "proxy_username": account.get("proxy_username"),
        "proxy_password": account.get("proxy_password"),
        "proxy_type": account.get("proxy_type", "Residential"),
    }


def _build_proxy_url(acc: Dict[str, Any]) -> Optional[str]:
    """Build a proxy URL from account proxy fields, or return None."""
    ip = acc.get("proxy_ip") or acc.get("ip")
    port = acc.get("proxy_port") or acc.get("port")
    if not ip or not port:
        return None
    user = acc.get("proxy_username") or acc.get("username")
    pwd = acc.get("proxy_password") or acc.get("password")
    auth = f"{user}:{pwd}@" if user and pwd else ""
    return f"http://{auth}{ip}:{port}"


def _build_stealth_script(user_agent: str, locale: str = "en-US") -> str:
    return f"""
    // ---- webdriver detection ----
    Object.defineProperty(navigator, 'webdriver', {{
        get: () => undefined,
        configurable: true,
    }});

    // ---- plugins (headless reports 0) ----
    Object.defineProperty(navigator, 'plugins', {{
        get: () => [1, 2, 3, 4, 5],
        configurable: true,
    }});

    // ---- languages ----
    Object.defineProperty(navigator, 'languages', {{
        get: () => ['{locale}', '{locale.split("-")[0]}'],
        configurable: true,
    }});

    // ---- chrome.runtime (headless leaves this undefined) ----
    if (!window.chrome) {{
        window.chrome = {{ runtime: {{}} }};
    }}
    Object.defineProperty(window.chrome, 'runtime', {{
        value: {{}},
        writable: false,
        configurable: true,
    }});

    // ---- screen size ----
    const fakeScreen = {{
        width: screen.width,
        height: screen.height,
        availWidth: screen.availWidth,
        availHeight: screen.availHeight,
        colorDepth: 24,
        pixelDepth: 24,
    }};
    Object.defineProperty(window, 'screen', {{
        get: () => fakeScreen,
        configurable: true,
    }});

    // ---- canvas fingerprint noise (small random offset) ----
    const originalToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function (type, quality) {{
        const canvas = this;
        const ctx = canvas.getContext('2d');
        if (ctx) {{
            const imageData = ctx.getImageData(0, 0, canvas.width, canvas.height);
            const pixels = imageData.data;
            for (let i = 0; i < pixels.length; i += 4) {{
                pixels[i]     = Math.min(255, Math.max(0, pixels[i]     + (Math.random() > 0.5 ? 1 : -1)));
                pixels[i + 1] = Math.min(255, Math.max(0, pixels[i + 1] + (Math.random() > 0.5 ? 1 : -1)));
                pixels[i + 2] = Math.min(255, Math.max(0, pixels[i + 2] + (Math.random() > 0.5 ? 1 : -1)));
            }}
            ctx.putImageData(imageData, 0, 0);
        }}
        return originalToDataURL.call(this, type, quality);
    }};

    // ---- WebGL vendor / renderer spoof ----
    const getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (param) {{
        if (param === 37445) return 'Intel Inc.';
        if (param === 37446) return 'Intel Iris OpenGL Engine';
        return getParameter.call(this, param);
    }};
    """


def _parse_cookies(cookies_raw: Optional[str]) -> list:
    """Deserialise cookies from the stored JSON string.

    Accepts:
      - JSON array string  '[{{"name":"c_user", ...}}]'
      - JSON object string '{{"c_user":"123", ...}}' (Netscape-style)
    Returns a list of dicts suitable for Playwright ``context.add_cookies()``.
    """
    if not cookies_raw:
        return []

    try:
        data = json.loads(cookies_raw)
    except json.JSONDecodeError:
        return []

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        out = []
        for key, value in data.items():
            if isinstance(value, dict) and "name" in value and "value" in value:
                out.append(value)
            else:
                out.append({"name": key, "value": str(value), "domain": ".facebook.com", "path": "/"})
        return out

    return []


async def _verify_proxy(page: Page, proxy_url: Optional[str], timeout_ms: int = 15000) -> None:
    """Navigate to ``api.ipify.org`` to confirm the proxy is alive.

    Raises ``ProxyDeadException`` if the page fails to load or returns
    an unexpected response.

    This check is skipped when *proxy_url* is ``None`` (direct connection).
    """
    if not proxy_url:
        return

    log.info("Verifying proxy %s ...", proxy_url.split("@")[-1] if "@" in proxy_url else proxy_url)
    try:
        resp = await page.goto("https://api.ipify.org?format=json", timeout=timeout_ms, wait_until="domcontentloaded")
        if not resp or not resp.ok:
            raise ProxyDeadException(
                f"Proxy health check failed — HTTP {resp.status if resp else 'no response'}"
            )
        body = await page.evaluate("() => document.body?.innerText || ''")
        log.info("Proxy is alive — outgoing IP: %s", body.strip())
    except ProxyDeadException:
        raise
    except Exception as exc:
        raise ProxyDeadException(f"Proxy health check error: {exc}")


async def launch_facebook_browser(
    account_data: Dict[str, Any],
    headless: bool = False,
    viewport: Optional[Dict[str, int]] = None,
    user_agent: Optional[str] = None,
) -> Tuple[BrowserContext, Page]:
    """Launch a persistent Chromium context with full anti-fingerprinting.

    Uses ``launch_persistent_context()`` so that every account gets an
    isolated browser profile (localStorage, IndexedDB, cache) stored on
    disk under ``profiles/``.  This dramatically improves Facebook's trust
    score across restarts.

    Parameters
    ----------
    account_data : dict
        Account dictionary from **Module 1** (``DatabaseManager``).
    headless : bool
        Run in headless mode (default ``False``).
    viewport : dict or None
        Explicit viewport.  A random human-like size is chosen when ``None``.
    user_agent : str or None
        Explicit UA.  A modern Windows / Chrome UA is chosen at random
        when ``None``.

    Returns
    -------
    (context, page)
        Caller is responsible for calling ``await context.close()`` and
        ``await context._farm_playwright.stop()``.

    Raises
    ------
    ProxyDeadException
        If a proxy is configured but fails the health check.
    """
    acc = _parse_account_data(account_data)
    proxy_url = _build_proxy_url(acc)
    selected_ua = user_agent or _random_user_agent()
    selected_vp = viewport or _random_viewport()
    locale = "en-US"

    # ── Headless mode override (from env / sidebar) ───────────────────
    if "FARM_HEADLESS" in os.environ:
        headless = os.environ["FARM_HEADLESS"].lower() == "true"

    # ── Ensure profiles directory exists ──────────────────────────────
    os.makedirs(_PROFILES_DIR, exist_ok=True)

    # ── Unique persistent profile path per account ────────────────────
    account_id = acc.get("id") or acc.get("username", "unknown")
    safe_id = str(account_id).replace(" ", "_").replace("/", "_")
    user_data_dir = tempfile.mkdtemp(prefix=f"fb_{safe_id}_", dir=_PROFILES_DIR)

    # ── Proxy config for launch ────────────────────────────────────────
    launch_opts = {
        "headless": headless,
        "args": _CHROME_ARGS + [
            f"--user-agent={selected_ua}",
            f"--lang={locale}",
            f"--window-size={selected_vp['width']},{selected_vp['height']}",
        ],
    }
    if proxy_url:
        launch_opts["proxy"] = {"server": proxy_url}

    # ── Start Playwright ──────────────────────────────────────────────
    playwright = await async_playwright().start()

    try:
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            **launch_opts,
            viewport=selected_vp,
            locale=locale,
            timezone_id="Asia/Phnom_Penh",
            geolocation={"latitude": 11.5564, "longitude": 104.9282},
            permissions=["geolocation"],
            device_scale_factor=1.0,
            is_mobile=False,
            has_touch=False,
            color_scheme="light",
            ignore_https_errors=False,
            no_viewport=False,
        )

        # Store references so the caller can clean up properly
        context._farm_playwright = playwright
        context._farm_user_data_dir = user_data_dir

        page = await context.new_page()

        # ── Block heavy resource types (CPU/RAM optimization) ─────────
        async def _block_resources(route):
            resource_type = route.request.resource_type
            url = route.request.url.lower()
            if resource_type in _BLOCKED_RESOURCE_TYPES:
                allowed = any(d in url for d in _ALLOWED_MEDIA_DOMAINS)
                if not allowed:
                    await route.abort()
                    return
            await route.continue_()

        await page.route("**/*", _block_resources)

        # ── Proxy health check (before any Facebook traffic) ──────────
        await _verify_proxy(page, proxy_url)

        # ── Inject anti-detection script into every page ──────────────
        stealth_script = _build_stealth_script(selected_ua, locale)
        await context.add_init_script(stealth_script)

        return context, page

    except Exception:
        await playwright.stop()
        raise
