"""
app.py  —  Streamlit Frontend Dashboard for the Bot Farm Controller.

Run with:  streamlit run app.py
"""

import asyncio
import json
import logging
import os
import sys
import threading
import time
import traceback
from typing import Optional, List

import streamlit as st

from database import DatabaseManager
from database.models import Account
from config import FarmConfig
from main import main as run_farm
from stealth_browser import launch_facebook_browser, ProxyDeadException
from farm_operations import facebook_login, boost_facebook_video_views

st.set_page_config(page_title="Farm Controller", page_icon="◈", layout="wide", initial_sidebar_state="expanded")

# ── Load .env file if it exists ──────────────────────────────────────────
_env_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.isfile(_env_path):
    with open(_env_path, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _, _v = _line.partition("=")
                _k = _k.strip()
                _v = _v.strip().strip("\"'")
                if _k and not os.environ.get(_k):
                    os.environ[_k] = _v

# ── Authentication Gate ──────────────────────────────────────────────────
_AUTH_USER = os.environ.get("FARM_USERNAME", "admin")
_AUTH_PASS = os.environ.get("FARM_PASSWORD", "admin")

if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False

if not st.session_state["authenticated"]:
    st.markdown("""
    <style>
        .main > div { padding-top:0 !important; }
        #root > div:first-child { padding-top:0 !important; }
    </style>
    """, unsafe_allow_html=True)
    _, c, _ = st.columns([1, 2, 1])
    with c:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("""<div style="text-align:center;font-size:1.4rem;font-weight:700;background:linear-gradient(135deg,#e0e0f0,#00b4d8);-webkit-background-clip:text;-webkit-text-fill-color:transparent;">Farm Controller</div>""", unsafe_allow_html=True)
        st.markdown("""<div style="text-align:center;font-size:0.7rem;color:#555577;letter-spacing:1px;text-transform:uppercase;margin-bottom:1.5rem;">Authentication Required</div>""", unsafe_allow_html=True)
        login_user = st.text_input("Username", key="login_user", placeholder="Enter username")
        login_pass = st.text_input("Password", type="password", key="login_pass", placeholder="Enter password")
        if st.button("Sign In", type="primary", use_container_width=True):
            if login_user == _AUTH_USER and login_pass == _AUTH_PASS:
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("Invalid username or password")
    st.stop()

# ── Professional Dark Theme CSS ──────────────────────────────────────────
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap');
    
    * { font-family: 'Plus Jakarta Sans', sans-serif; }
    html, body, [data-testid="stAppViewContainer"] { background: #0a0a0f; color: #e0e0e0; }
    .stApp { background: #0a0a0f; }
    
    /* Sidebar */
    [data-testid="stSidebar"] { background: #0f0f18; border-right: 1px solid #1a1a2e; }
    [data-testid="stSidebar"] .stMarkdown h1, [data-testid="stSidebar"] h2, [data-testid="stSidebar"] h3 { color: #c0c0e0; }
    
    /* Widgets */
    .stSlider label, .stSelectbox label, .stNumberInput label, .stTextInput label { color: #8888aa !important; font-weight: 500; font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.5px; }
    div[data-baseweb="select"] > div, input[type="text"], input[type="password"], input[type="number"] { background: #151525 !important; border: 1px solid #2a2a40 !important; color: #e0e0e0 !important; border-radius: 8px !important; }
    div[data-baseweb="select"] > div:hover { border-color: #00b4d8 !important; }
    .stSlider div[data-baseweb="slider"] div[role="slider"] { background: #00b4d8 !important; }
    
    /* Buttons */
    .stButton button { border-radius: 10px; font-weight: 700; font-size: 0.85rem; padding: 0.5rem 1.2rem; transition: all 0.2s ease; letter-spacing: 0.3px; border: none; }
    .stButton button:hover { transform: translateY(-1px); box-shadow: 0 6px 20px rgba(0, 180, 216, 0.3); }
    .stButton button:active { transform: translateY(0); }
    .stButton button[kind="primary"] { background: linear-gradient(135deg, #00b4d8, #0077b6); color: white !important; }
    .stButton button[kind="primary"]:hover { box-shadow: 0 6px 25px rgba(0, 180, 216, 0.4); }
    .stButton button[kind="secondary"] { background: #1a1a2e; color: #c0c0e0 !important; border: 1px solid #2a2a40 !important; }
    .stButton button[kind="secondary"]:hover { border-color: #00b4d8 !important; background: #1a1a30; }
    .stButton button:disabled { opacity: 0.4; cursor: not-allowed; transform: none !important; }
    
    /* Dataframe */
    [data-testid="stDataFrame"] { background: transparent; }
    [data-testid="stDataFrame"] th { background: #0f0f18 !important; color: #8888aa !important; font-weight: 600; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.5px; border-bottom: 1px solid #1a1a2e !important; }
    [data-testid="stDataFrame"] td { background: transparent !important; color: #c0c0d0 !important; border-bottom: 1px solid #151525 !important; font-size: 0.85rem; }
    
    /* Expander */
    .streamlit-expanderHeader { background: #0f0f18; border: 1px solid #1a1a2e; border-radius: 10px !important; font-weight: 600; color: #c0c0e0; }
    .streamlit-expanderContent { background: #0a0a0f; border: 1px solid #1a1a2e; border-top: none; border-radius: 0 0 10px 10px; padding: 1.2rem; }
    
    /* Text area */
    textarea { background: #151525 !important; border: 1px solid #2a2a40 !important; color: #e0e0e0 !important; border-radius: 8px !important; font-family: 'JetBrains Mono', monospace !important; font-size: 0.8rem !important; }
    textarea:focus { border-color: #00b4d8 !important; box-shadow: 0 0 0 2px rgba(0, 180, 216, 0.15) !important; }
    
    /* Progress bar */
    .stProgress > div > div { background: linear-gradient(90deg, #00b4d8, #00e676) !important; border-radius: 4px; }
    
    /* Divider */
    hr { border-color: #1a1a2e !important; margin: 1.5rem 0 !important; }
    
    /* Info / Success / Error boxes */
    .stAlert { border-radius: 10px; border: none; background: #151525; }
    .stAlert[data-baseweb="notification"] { border-left: 3px solid; }
    
    /* Headers */
    h1 { font-weight: 800; font-size: 1.6rem; letter-spacing: -0.5px; background: linear-gradient(135deg, #e0e0f0, #00b4d8); -webkit-background-clip: text; -webkit-text-fill-color: transparent; margin-bottom: 0.3rem !important; }
    h2 { font-weight: 700; font-size: 1.15rem; color: #c0c0e0; letter-spacing: -0.3px; margin-top: 0.5rem !important; }
    h3 { font-weight: 600; font-size: 0.95rem; color: #8888aa; }
    
    /* Log terminal */
    .log-container { background: #0a0a12; border: 1px solid #1a1a2e; border-radius: 10px; padding: 1rem; font-family: 'JetBrains Mono', monospace; font-size: 0.78rem; height: 380px; overflow-y: auto; color: #c0c0d0; }
    .log-entry { line-height: 1.6; }
    
    /* Custom metric card */
    .metric-card { background: linear-gradient(135deg, #0f0f1e, #15152a); border: 1px solid #1a1a2e; border-radius: 12px; padding: 1.2rem 1.2rem; transition: all 0.2s ease; }
    .metric-card:hover { border-color: #2a2a45; transform: translateY(-1px); box-shadow: 0 4px 20px rgba(0,0,0,0.3); }
    .metric-card .label { font-size: 0.7rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; color: #8888aa; margin-bottom: 0.3rem; }
    .metric-card .value { font-size: 1.6rem; font-weight: 800; letter-spacing: -0.5px; }
    .metric-card .sub { font-size: 0.7rem; color: #666688; margin-top: 0.2rem; }
</style>
""", unsafe_allow_html=True)

# ── Streamlit log handler ──────────────────────────────────────────────
class StreamlitLogHandler(logging.Handler):
    def __init__(self, key: str = "logs", max_entries: int = 250):
        super().__init__()
        self._key = key
        self._max = max_entries
        self.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
    def emit(self, record: logging.LogRecord) -> None:
        if self._key not in st.session_state:
            st.session_state[self._key] = []
        st.session_state[self._key].append(self.format(record))
        if len(st.session_state[self._key]) > self._max:
            st.session_state[self._key] = st.session_state[self._key][-self._max:]

def _install_log_handler():
    if "log_handler_installed" in st.session_state:
        return
    # Suppress console output from farm loggers — UI only
    for name in ("farm", "farm.stealth", "farm.db", "rerun", "verify"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = False
        logger.addHandler(StreamlitLogHandler())
        logger.setLevel(logging.INFO)
    st.session_state["log_handler_installed"] = True

# ── Background thread helpers ───────────────────────────────────────────
def _run_farm_in_thread(env_overrides: dict):
    for key, value in env_overrides.items():
        os.environ[key] = str(value)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    st.session_state["farm_loop"] = loop
    try:
        loop.run_until_complete(run_farm())
    except asyncio.CancelledError:
        logging.getLogger("farm").info("Farm cancelled")
    except Exception as exc:
        logging.getLogger("farm").error("Farm crashed: %s", exc)
    finally:
        loop.close()
        st.session_state["farm_running"] = False
        st.session_state["farm_loop"] = None
        st.session_state["farm_thread"] = None

def _start_farm():
    if st.session_state.get("farm_running"):
        return
    show = st.session_state.get("sidebar_headless", False)
    overrides = {
        "FARM_MAX_CONCURRENT": str(st.session_state.get("sidebar_concurrent", 7)),
        "FARM_TARGET_URL": st.session_state.get("sidebar_url", ""),
        "FARM_WATCH_TIME_SEC": str(st.session_state.get("sidebar_watch_time", 3)),
        "FARM_WARMUP_MINUTES": "0",
        "FARM_TARGET_VIEW_COUNT": str(st.session_state.get("sidebar_target_views", 100)),
        "FARM_HEADLESS": str(not show),
    }
    enc_key = st.session_state.get("sidebar_encryption_key", "")
    if enc_key:
        overrides["FARM_ENCRYPTION_KEY"] = enc_key
    st.session_state["farm_running"] = True
    st.session_state["logs"] = []
    st.session_state["farm_stop_requested"] = False
    st.session_state["diag_running"] = False
    st.session_state["view_count_start"] = db.get_total_successful_views()
    thread = threading.Thread(target=_run_farm_in_thread, args=(overrides,), daemon=True, name="farm-worker")
    st.session_state["farm_thread"] = thread
    thread.start()

def _stop_farm():
    st.session_state["farm_stop_requested"] = True
    loop = st.session_state.get("farm_loop")
    if loop and loop.is_running():
        for task in asyncio.all_tasks(loop):
            task.cancel()
        loop.call_soon_threadsafe(loop.stop)

def _run_diagnostic_in_thread(cfg: FarmConfig):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    st.session_state["diag_loop"] = loop
    log = logging.getLogger("rerun")
    try:
        loop.run_until_complete(_diagnostic_async(cfg))
    except asyncio.CancelledError:
        log.info("Diagnostic cancelled")
    except Exception as exc:
        log.error("Diagnostic crashed: %s", exc)
    finally:
        loop.close()
        st.session_state["diag_running"] = False
        st.session_state["diag_loop"] = None

async def _diagnostic_async(cfg: FarmConfig):
    log = logging.getLogger("rerun")
    db = DatabaseManager("farm.db")
    acc = db.get_account(1)
    if not acc:
        log.warning("No account found")
        return
    acc_dict = acc.__dict__.copy()
    proxy = db.get_proxy(acc.proxy_id) if acc.proxy_id else None
    if proxy:
        acc_dict.update(proxy_ip=proxy.ip, proxy_port=proxy.port, proxy_username=proxy.username,
                        proxy_password=proxy.password, proxy_type=proxy.proxy_type)
    db.update_account(1, status="Active")
    context = None
    try:
        log.info("Launching browser ...")
        show = st.session_state.get("sidebar_headless", False)
        context, page = await launch_facebook_browser(acc_dict, headless=not show)
        log.info("Logging into Facebook ...")
        ok = await facebook_login(page, acc_dict, db=db)
        if ok:
            log.info("LOGIN OK — boosting views for 20s")
            await boost_facebook_video_views(page, cfg.target_video_url, watch_time_sec=20, db=db, account_data=acc_dict)
            log.info("DIAGNOSTIC PASSED")
        else:
            log.warning("LOGIN FAILED")
    except Exception as exc:
        log.error("Error: %s", exc)
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
            pw = getattr(context, "_farm_playwright", None)
            if pw:
                try:
                    await pw.stop()
                except Exception:
                    pass
        db.close()

def _start_diagnostic():
    if st.session_state.get("diag_running") or st.session_state.get("farm_running"):
        return
    st.session_state["diag_running"] = True
    st.session_state["logs"] = []
    cfg = FarmConfig()
    thread = threading.Thread(target=_run_diagnostic_in_thread, args=(cfg,), daemon=True, name="diag-worker")
    st.session_state["diag_thread"] = thread
    thread.start()

def _fmt_watch(seconds: int) -> str:
    h, m = divmod(seconds, 3600)
    m, s = divmod(m, 60)
    if h: return f"{h}h {m}m"
    if m: return f"{m}m {s}s"
    return f"{s}s"

# ── Init session state ─────────────────────────────────────────────────
for key in ("logs", "farm_running", "farm_stop_requested", "diag_running"):
    if key not in st.session_state:
        st.session_state[key] = False if "running" in key or key == "farm_stop_requested" else []
_install_log_handler()

db = DatabaseManager("farm.db")
stats = db.get_stats()

# ===================================================================
# HEADER
# ===================================================================
st.markdown("""
<div style="display:flex;align-items:center;gap:12px;margin-bottom:4px;">
    <div style="background:linear-gradient(135deg,#00b4d8,#0077b6);width:38px;height:38px;border-radius:10px;display:flex;align-items:center;justify-content:center;font-size:1.3rem;color:white;font-weight:800;">F</div>
    <div>
        <div style="font-size:1.5rem;font-weight:800;background:linear-gradient(135deg,#e0e0f0,#00b4d8);-webkit-background-clip:text;-webkit-text-fill-color:transparent;letter-spacing:-0.5px;">Farm Controller</div>
        <div style="font-size:0.75rem;color:#666688;letter-spacing:0.3px;">AUTOMATION DASHBOARD</div>
    </div>
</div>
""", unsafe_allow_html=True)

# ── Metric Cards ───────────────────────────────────────────────────────
total_views = db.get_total_successful_views()
total_fails = db.get_total_failed_actions()
total_watch_sec = db.get_total_watch_time_seconds()
farm_active = st.session_state.get("farm_running", False)
diag_active = st.session_state.get("diag_running", False)
view_target = st.session_state.get("sidebar_target_views", 100)
view_start = st.session_state.get("view_count_start", 0)
views_this_run = total_views - view_start
target_reached = farm_active and view_target > 0 and views_this_run >= view_target

mc1, mc2, mc3, mc4, mc5 = st.columns(5)
with mc1:
    st.markdown(f"""<div class="metric-card"><div class="label">VIEWS DELIVERED</div><div class="value" style="color:#ffd700;">{total_views}</div></div>""", unsafe_allow_html=True)
with mc2:
    if farm_active and view_target > 0:
        label = "TARGET MET" if target_reached else "RUN PROGRESS"
        pct = min(views_this_run / max(view_target, 1), 1.0) * 100
        st.markdown(f"""<div class="metric-card"><div class="label">{label}</div><div class="value" style="color:#00e676;font-size:1.2rem;">{views_this_run} / {view_target}</div><div class="sub">{pct:.0f}% complete</div></div>""", unsafe_allow_html=True)
    else:
        st.markdown(f"""<div class="metric-card"><div class="label">WORKERS</div><div class="value" style="color:#4fc3f7;">{1 if farm_active else 0}</div><div class="sub">{'Running' if farm_active else 'Idle'}</div></div>""", unsafe_allow_html=True)
with mc3:
    st.markdown(f"""<div class="metric-card"><div class="label">WATCH TIME</div><div class="value" style="color:#69f0ae;font-size:1.2rem;">{_fmt_watch(total_watch_sec)}</div></div>""", unsafe_allow_html=True)
with mc4:
    st.markdown(f"""<div class="metric-card"><div class="label">ACTIVE</div><div class="value" style="color:#00e676;">{stats['active']}</div></div>""", unsafe_allow_html=True)
with mc5:
    st.markdown(f"""<div class="metric-card"><div class="label">FAILED</div><div class="value" style="color:#ff5252;">{total_fails}</div></div>""", unsafe_allow_html=True)

if farm_active and view_target > 0:
    st.progress(min(views_this_run / max(view_target, 1), 1.0))

st.markdown("<hr>", unsafe_allow_html=True)

# ===================================================================
# SIDEBAR
# ===================================================================
with st.sidebar:
    st.markdown("### CONFIGURATION")
    st.session_state["sidebar_concurrent"] = st.number_input("Concurrent Browsers", 1, 20, st.session_state.get("sidebar_concurrent", 7))
    st.session_state["sidebar_url"] = st.text_input("Target URL", st.session_state.get("sidebar_url", "https://www.facebook.com/share/r/18iB8W9FgD/"))

    speed_opts = {"\u25b6 Very Fast (3s)": 3, "\u25b6 Fast (5s)": 5, "\u25b6 Normal (10s)": 10, "\u25b6 Slow (20s)": 20, "\u25b6 Very Slow (30s)": 30}
    spd = st.selectbox("Boost Speed", list(speed_opts.keys()), index=0)
    st.session_state["sidebar_watch_time"] = speed_opts[spd]

    st.session_state["sidebar_target_views"] = st.number_input("Target Views", 1, 99999, st.session_state.get("sidebar_target_views", 100), step=10)
    st.session_state["sidebar_headless"] = st.checkbox("Headless Mode (invisible browsers)", value=False)
    st.markdown("""<div style="font-size:0.7rem;color:#666688;margin:-8px 0 12px 0;padding-left:4px;">Saves 50% CPU and RAM</div>""", unsafe_allow_html=True)
    st.session_state["sidebar_encryption_key"] = st.text_input("Encryption Key", type="password", value=st.session_state.get("sidebar_encryption_key", ""))

# ===================================================================
# CONTROL CENTER
# ===================================================================
st.markdown("### CONTROL CENTER")
busy = farm_active or diag_active
cc1, cc2, cc3 = st.columns([2, 2, 3])
with cc1:
    st.button("START FARM", type="primary", use_container_width=True, disabled=farm_active, on_click=_start_farm)
with cc2:
    st.button("FORCE STOP", type="secondary", use_container_width=True, disabled=not farm_active, on_click=_stop_farm)
with cc3:
    st.button("INTEGRATION TEST", type="secondary", use_container_width=True, disabled=busy, on_click=_start_diagnostic)

st.markdown("<hr>", unsafe_allow_html=True)

# ===================================================================
# ACCOUNT TABLE
# ===================================================================
st.markdown("### ACCOUNTS")

all_accounts: List[Account] = db.list_accounts(limit=500)
if all_accounts:
    rows = []
    for a in all_accounts:
        p = db.get_proxy(a.proxy_id) if a.proxy_id else None
        rows.append({"ID": a.id, "Username": a.username, "Platform": a.platform or "—",
                     "Status": a.status, "Proxy": f"{p.ip}:{p.port}" if p else "—",
                     "2FA": "✅" if a.two_factor_secret else "—",
                     "Updated": (a.updated_at or "")[:10]})
    st.dataframe(rows, use_container_width=True, hide_index=True)

with st.expander("➕ Add Account (Cookie Inject)"):
    with st.form("add_account_form", clear_on_submit=True):
        new_platform = st.selectbox("Platform", ["facebook", "tiktok", "youtube"])
        cookies_json = st.text_area("Paste Cookie JSON Array", height=180,
            placeholder='[{"domain": ".facebook.com", "name": "c_user", "value": "12345", ...}]')
        if st.form_submit_button("💾 Save Account"):
            if not cookies_json.strip():
                st.error("Paste cookie JSON first.")
            else:
                try:
                    parsed = json.loads(cookies_json)
                except json.JSONDecodeError as e:
                    st.error(f"Invalid JSON: {e}")
                    st.rerun()
                if not isinstance(parsed, list):
                    st.error("Must be a JSON array.")
                    st.rerun()
                c_user = next((c.get("value", "unknown") for c in parsed if c.get("name") == "c_user"), "unknown")
                db.add_account(username=f"fb_{c_user}", password="", email="", platform=new_platform,
                               status="Active", cookies=cookies_json)
                st.success(f"Account fb_{c_user} saved ({len(parsed)} cookies)")
                st.rerun()

st.markdown("<hr>", unsafe_allow_html=True)

# ===================================================================
# LOG TERMINAL
# ===================================================================
st.markdown("### LIVE LOGS")
logs = st.session_state.get("logs", [])
log_text = "\n".join(logs[-80:]) if logs else "No logs yet."
st.text_area(label="", value=log_text, height=360, key="log_terminal", label_visibility="collapsed")

if st.session_state.get("farm_running") or st.session_state.get("diag_running"):
    time.sleep(1.5)
    st.rerun()

# ===================================================================
# TELEMETRY TABLE
# ===================================================================
history = db.get_live_farm_history(limit=50)
if history:
    st.markdown("### PRODUCTION LOGS")
    display = []
    for row in history:
        icon = "🟢" if row["status"] == "SUCCESS" else "🔴"
        display.append({"Time": (row["timestamp"] or "")[:19], "Account": row["account_username"],
                        "Result": f"{icon} {row['status']}",
                        "Watch": f"{row['watch_time_achieved']}s" if row["watch_time_achieved"] else "—",
                        "URL": (row["video_url"] or "")[:50]})
    st.dataframe(display, use_container_width=True, hide_index=True)

# ── Footer ──────────────────────────────────────────────────────────────
if not farm_active and st.session_state.get("farm_stop_requested"):
    st.info("Farm operation stopped — review logs above.")
    st.session_state["farm_stop_requested"] = False

if not diag_active and any("DIAGNOSTIC PASSED" in l for l in st.session_state.get("logs", [])):
    st.success("Diagnostic passed — all systems operational")
