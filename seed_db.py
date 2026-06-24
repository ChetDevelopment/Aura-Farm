"""
One-time database seed script for Aura-Farm.
Run this ONCE after deploying to create the schema and add accounts/proxies.

Usage:
    python seed_db.py --help
    python seed_db.py init
    python seed_db.py add-account --username fb_12345 --cookies '[{"name":"c_user","value":"12345"}]'
    python seed_db.py add-proxy --ip 1.2.3.4 --port 8080 --type Residential
    python seed_db.py stats
"""

import argparse
import json
import sys
import os

from database import DatabaseManager


def cmd_init(args):
    db = DatabaseManager("farm.db")
    stats = db.get_stats()
    print(f"✔  Database initialized: farm.db")
    print(f"   Accounts: {stats['total_accounts']}")
    print(f"   Proxies:  {stats['total_proxies']}")


def cmd_add_account(args):
    db = DatabaseManager("farm.db")
    cookies = args.cookies or "[]"
    if os.path.isfile(cookies):
        with open(cookies) as f:
            cookies = f.read()
    try:
        parsed = json.loads(cookies)
        if isinstance(parsed, list):
            cookies = json.dumps(parsed)
    except json.JSONDecodeError:
        pass
    pid = db.add_account(
        username=args.username,
        password=args.password or "",
        email=args.email or "",
        platform=args.platform or "facebook",
        status=args.status or "Active",
        cookies=cookies,
        two_factor_secret=args.twofa or None,
    )
    print(f"✔  Account added: id={pid}, username={args.username}")


def cmd_add_proxy(args):
    db = DatabaseManager("farm.db")
    pid = db.add_proxy(
        ip=args.ip,
        port=args.port,
        username=args.proxy_user or None,
        password=args.proxy_pass or None,
        proxy_type=args.type or "Residential",
    )
    print(f"✔  Proxy added: id={pid}, {args.ip}:{args.port} ({args.type})")


def cmd_stats(args):
    db = DatabaseManager("farm.db")
    stats = db.get_stats()
    total_views = db.get_total_successful_views()
    total_fails = db.get_total_failed_actions()
    total_watch = db.get_total_watch_time_seconds()
    print("── Database Stats ──")
    print(f"  Accounts:  {stats['total_accounts']} total, {stats['active']} active, {stats['warm_up']} warm-up, {stats['suspended']} suspended")
    print(f"  Proxies:   {stats['total_proxies']} total, {stats['available_proxies']} available")
    print(f"  Views:     {total_views} successful, {total_fails} failed")
    print(f"  Watch:     {total_watch}s total")


def main():
    parser = argparse.ArgumentParser(description="Seed/manage the Aura-Farm database")
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="Initialize database (create schema)")

    p_acc = sub.add_parser("add-account", help="Add a Facebook account")
    p_acc.add_argument("--username", required=True)
    p_acc.add_argument("--password", default="")
    p_acc.add_argument("--email", default="")
    p_acc.add_argument("--platform", default="facebook")
    p_acc.add_argument("--status", default="Active")
    p_acc.add_argument("--cookies", default="", help="JSON string or path to cookie file")
    p_acc.add_argument("--twofa", default="", help="2FA TOTP secret")

    p_proxy = sub.add_parser("add-proxy", help="Add a proxy server")
    p_proxy.add_argument("--ip", required=True)
    p_proxy.add_argument("--port", required=True, type=int)
    p_proxy.add_argument("--proxy-user", default="")
    p_proxy.add_argument("--proxy-pass", default="")
    p_proxy.add_argument("--type", default="Residential", choices=["Residential", "Mobile", "Datacenter"])

    p_stats = sub.add_parser("stats", help="Show database statistics")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    handlers = {
        "init": cmd_init,
        "add-account": cmd_add_account,
        "add-proxy": cmd_add_proxy,
        "stats": cmd_stats,
    }
    handlers[args.command](args)


if __name__ == "__main__":
    main()
