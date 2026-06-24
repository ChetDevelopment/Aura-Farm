import asyncio
import math
import random
from typing import Optional, Tuple, List

from playwright.async_api import Page, Locator


# ---------------------------------------------------------------------------
# Keyboard adjacency map (QWERTY) – used for realistic typos
# ---------------------------------------------------------------------------
_QWERTY_NEARBY = {
    "q": ["w", "a", "s"],
    "w": ["q", "e", "a", "s", "d"],
    "e": ["w", "r", "s", "d", "f"],
    "r": ["e", "t", "d", "f", "g"],
    "t": ["r", "y", "f", "g", "h"],
    "y": ["t", "u", "g", "h", "j"],
    "u": ["y", "i", "h", "j", "k"],
    "i": ["u", "o", "j", "k", "l"],
    "o": ["i", "p", "k", "l"],
    "p": ["o", "l"],
    "a": ["q", "w", "s", "z", "x"],
    "s": ["q", "w", "e", "a", "d", "z", "x", "c"],
    "d": ["w", "e", "r", "s", "f", "x", "c", "v"],
    "f": ["e", "r", "t", "d", "g", "c", "v", "b"],
    "g": ["r", "t", "y", "f", "h", "v", "b", "n"],
    "h": ["t", "y", "u", "g", "j", "b", "n", "m"],
    "j": ["y", "u", "i", "h", "k", "n", "m"],
    "k": ["u", "i", "o", "j", "l", "m"],
    "l": ["i", "o", "p", "k"],
    "z": ["a", "s", "x"],
    "x": ["z", "a", "s", "d", "c"],
    "c": ["x", "s", "d", "f", "v"],
    "v": ["c", "d", "f", "g", "b"],
    "b": ["v", "f", "g", "h", "n"],
    "n": ["b", "g", "h", "j", "m"],
    "m": ["n", "h", "j", "k"],
}

# Shifted characters (upper row) map to their unshifted equivalent for typo logic
_SHIFT_MAP = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
    "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\",
    ":": ";", '"': "'", "<": ",", ">": ".", "?": "/",
    "~": "`",
}

_TYPO_PROBABILITY = 0.05
_TYPO_PAUSE = 0.4
_KEYSTROKE_MIN = 0.08
_KEYSTROKE_MAX = 0.28

# ---------------------------------------------------------------------------
# Scrolling constants
# ---------------------------------------------------------------------------
_SCROLL_STEP_MIN = 30
_SCROLL_STEP_MAX = 70
_SCROLL_PAUSE_MIN = 0.1
_SCROLL_PAUSE_MAX = 0.3
_LONG_READ_PAUSE_MIN = 2.0
_LONG_READ_PAUSE_MAX = 4.0
_LONG_PAUSE_EVERY_N_STEPS = 8  # every ~8 steps pause longer


def _random_typo_char(original: str) -> str:
    """Return a nearby key for typo simulation, preserving case."""
    lower = original.lower()
    candidates = _QWERTY_NEARBY.get(lower)
    if not candidates:
        return original
    typo_lower = random.choice(candidates)
    return typo_lower.upper() if original.isupper() else typo_lower


def _bezier_point(
    t: float,
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    p3: Tuple[float, float],
) -> Tuple[float, float]:
    """Evaluate a cubic Bézier curve at parameter *t* (0..1)."""
    u = 1 - t
    x = u ** 3 * p0[0] + 3 * u ** 2 * t * p1[0] + 3 * u * t ** 2 * p2[0] + t ** 3 * p3[0]
    y = u ** 3 * p0[1] + 3 * u ** 2 * t * p1[1] + 3 * u * t ** 2 * p2[1] + t ** 3 * p3[1]
    return x, y


def _generate_mouse_path(
    start_x: float,
    start_y: float,
    end_x: float,
    end_y: float,
    steps: int = 30,
) -> List[Tuple[float, float]]:
    """Generate a non-linear mouse path using a cubic Bézier curve.

    Control points are randomly offset from the straight line to create a
    human-like, slightly wobbly trajectory.
    """
    dx = end_x - start_x
    dy = end_y - start_y
    dist = math.hypot(dx, dy)

    if dist < 10:
        return [(end_x, end_y)]

    # Control points offset perpendicularly to the travel direction
    offset_scale = max(30, dist * 0.15) * random.uniform(0.5, 1.8)
    perp_x = -dy / max(dist, 1)
    perp_y = dx / max(dist, 1)

    cp1 = (
        start_x + dx * 0.25 + perp_x * offset_scale * random.uniform(-1, 1),
        start_y + dy * 0.25 + perp_y * offset_scale * random.uniform(-1, 1),
    )
    cp2 = (
        start_x + dx * 0.75 + perp_x * offset_scale * random.uniform(-1, 1),
        start_y + dy * 0.75 + perp_y * offset_scale * random.uniform(-1, 1),
    )

    p0 = (start_x, start_y)
    p3 = (end_x, end_y)

    path = [_bezier_point(t, p0, cp1, cp2, p3) for t in [i / steps for i in range(steps + 1)]]
    return path


async def _get_element_center(page: Page, selector: str) -> Optional[Tuple[float, float]]:
    """Return the centre coordinates of an element, or None."""
    try:
        el = await page.query_selector(selector)
        if not el:
            return None
        box = await el.bounding_box()
        if not box:
            return None
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    except Exception:
        return None


async def _scroll_element_into_view(page: Page, selector: str) -> None:
    """Gently scroll the element into the visible viewport."""
    try:
        await page.evaluate(
            """(sel) => {
                const el = document.querySelector(sel);
                if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }""",
            selector,
        )
        await asyncio.sleep(random.uniform(0.5, 1.2))
    except Exception:
        pass


# ===================================================================
# PUBLIC API
# ===================================================================

async def human_type(
    page: Page,
    selector: str,
    text: str,
    *,
    keystroke_min: float = _KEYSTROKE_MIN,
    keystroke_max: float = _KEYSTROKE_MAX,
    typo_probability: float = _TYPO_PROBABILITY,
) -> None:
    """Simulate human typing into an input field.

    * Clicks the element first via :func:`human_move_and_click`.
    * Types each character individually with a random delay per keystroke.
    * Has a *typo_probability* chance per character to:
        - Type a wrong adjacent key
        - Pause ~400 ms
        - Press Backspace
        - Type the correct key
    """
    await human_move_and_click(page, selector)

    for char in text:
        # Decide whether to make a typo on this character
        if random.random() < typo_probability and char.isprintable():
            typo_char = _random_typo_char(char)
            if typo_char != char:
                await page.keyboard.press(typo_char)
                await asyncio.sleep(_TYPO_PAUSE + random.uniform(-0.1, 0.1))
                await page.keyboard.press("Backspace")
                await asyncio.sleep(random.uniform(0.1, 0.2))

        await page.keyboard.press(char)
        await asyncio.sleep(random.uniform(keystroke_min, keystroke_max))


async def human_scroll(
    page: Page,
    direction: str = "down",
    distance: Optional[int] = None,
    *,
    step_min: int = _SCROLL_STEP_MIN,
    step_max: int = _SCROLL_STEP_MAX,
    pause_min: float = _SCROLL_PAUSE_MIN,
    pause_max: float = _SCROLL_PAUSE_MAX,
    long_pause_min: float = _LONG_READ_PAUSE_MIN,
    long_pause_max: float = _LONG_READ_PAUSE_MAX,
    long_pause_interval: int = _LONG_PAUSE_EVERY_N_STEPS,
) -> None:
    """Smoothly scroll the page in small randomised increments.

    Parameters
    ----------
    direction : "down" | "up"
    distance : int
        Total pixels to scroll.  If ``None``, scroll several viewport-heights
        worth (simulating feed browsing).
    step_min, step_max : int
        Per-step scroll range in pixels.
    pause_min, pause_max : float
        Seconds to pause between scroll steps.
    long_pause_min, long_pause_max : float
        Seconds to pause every *long_pause_interval* steps (simulates reading).
    """
    if direction not in ("down", "up"):
        direction = "down"

    sign = -1 if direction == "down" else 1  # Playwright uses negative Y for scroll-down

    if distance is None:
        viewport_height = await page.evaluate("window.innerHeight")
        distance = viewport_height * random.randint(2, 5)

    total = 0
    step_count = 0

    while total < distance:
        remaining = distance - total
        step = min(random.randint(step_min, step_max), remaining)
        total += step
        step_count += 1

        await page.evaluate(f"window.scrollBy(0, {sign * step})")
        await asyncio.sleep(random.uniform(pause_min, pause_max))

        if step_count % long_pause_interval == 0:
            await asyncio.sleep(random.uniform(long_pause_min, long_pause_max))


async def human_move_and_click(
    page: Page,
    selector: str,
    *,
    move_steps: int = 30,
    move_delay: float = 0.005,
) -> None:
    """Move the mouse along a natural Bézier path to *selector* and click.

    The element is first scrolled into view, then the cursor traces a
    curved, slightly-wobbly trajectory from its current position to the
    centre of the target element before clicking.
    """
    await _scroll_element_into_view(page, selector)
    center = await _get_element_center(page, selector)
    if not center:
        raise ValueError(f"Cannot locate element: {selector}")

    current_pos = await page.evaluate("({x: window.mouseX || 0, y: window.mouseY || 0})")
    start_x = current_pos.get("x", 0)
    start_y = current_pos.get("y", 0)

    path = _generate_mouse_path(start_x, start_y, center[0], center[1], steps=move_steps)

    for px, py in path:
        await page.mouse.move(px, py)
        await asyncio.sleep(move_delay * random.uniform(0.5, 1.5))

    # Small random pause before clicking (humans hesitate slightly)
    await asyncio.sleep(random.uniform(0.05, 0.18))
    await page.mouse.click(center[0], center[1])


async def human_hover(page: Page, selector: str) -> None:
    """Move the mouse to *selector* and hover for a random duration."""
    center = await _get_element_center(page, selector)
    if not center:
        return

    current_pos = await page.evaluate("({x: window.mouseX || 0, y: window.mouseY || 0})")
    start_x = current_pos.get("x", 0)
    start_y = current_pos.get("y", 0)

    path = _generate_mouse_path(start_x, start_y, center[0], center[1], steps=20)
    for px, py in path:
        await page.mouse.move(px, py)
        await asyncio.sleep(random.uniform(0.004, 0.012))

    dwell = random.uniform(0.8, 3.0)
    await asyncio.sleep(dwell)


async def perform_micro_actions(page: Page) -> None:
    """Simulate random micro-behaviours a real user would exhibit.

    Each call randomly picks one or two of the following:
      * Hover over a visible post or link.
      * Small mouse wiggle (5-15 px jitter).
      * Brief scroll-up then scroll-down (simulating glancing back up).
      * Nothing (30 % chance — real users stare sometimes).
    """
    action_roll = random.random()

    if action_roll < 0.20:
        # Hover over a random visible element
        candidates = await page.evaluate("""
            () => {
                const tags = ['a', 'article', 'div[role="article"]', 'span', 'h3', 'h2'];
                const els = [];
                for (const tag of tags) {
                    const nodes = document.querySelectorAll(tag);
                    for (const n of nodes) {
                        const r = n.getBoundingClientRect();
                        if (r.width > 50 && r.height > 20 && r.top > 0 && r.bottom < window.innerHeight) {
                            els.push(tag);
                            break;
                        }
                    }
                }
                return els.length ? els[Math.floor(Math.random() * els.length)] : null;
            }
        """)
        if candidates:
            try:
                await human_hover(page, candidates)
            except Exception:
                pass

    elif action_roll < 0.40:
        # Mouse wiggle — tiny jitter at the current position
        pos = await page.evaluate("({x: window.mouseX || 0, y: window.mouseY || 0})")
        for _ in range(random.randint(3, 8)):
            jitter_x = pos.get("x", 0) + random.uniform(-8, 8)
            jitter_y = pos.get("y", 0) + random.uniform(-8, 8)
            await page.mouse.move(jitter_x, jitter_y)
            await asyncio.sleep(random.uniform(0.02, 0.08))

    elif action_roll < 0.65:
        # Brief scroll-up then scroll-down
        viewport_h = await page.evaluate("window.innerHeight")
        nudge = random.randint(100, 250)
        await page.evaluate(f"window.scrollBy(0, {-nudge})")
        await asyncio.sleep(random.uniform(0.3, 0.8))
        await page.evaluate(f"window.scrollBy(0, {nudge})")
        await asyncio.sleep(random.uniform(0.2, 0.5))

    # 35 % chance — do nothing (natural idle behaviour)
