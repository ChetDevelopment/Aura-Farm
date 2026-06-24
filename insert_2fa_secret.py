"""
insert_2fa_secret.py  —  One-time setup to store your Facebook TOTP 2FA seed.

Run this once before ``rerun_farm_test.py`` so the automated pyotp solver
can generate login codes without manual intervention.

Usage:
  1. Edit ``MY_FACEBOOK_2FA_SECRET`` below with your alphanumeric key.
  2. Run:  python insert_2fa_secret.py
"""

from database import DatabaseManager

# ── ⚙️  CONFIGURATION  ──────────────────────────────────────────────────
# Replace "YOUR_SECRET_HERE" with the actual alphanumeric TOTP seed from
# Facebook's Two-Factor Authentication settings.
#
# Where to find it:
#   Facebook → Settings → Security and Login →
#   Two-Factor Authentication → "Set up" or "Edit" →
#   The key is shown as a long alphanumeric string (e.g. "W6S7 XDR4 ...")
#
# Facebook keys often include spaces or dashes — the script handles those.
MY_FACEBOOK_2FA_SECRET = "YOUR_SECRET_HERE"
# ─────────────────────────────────────────────────────────────────────────

ACCOUNT_ID = 1  # Our primary test account (Froxy Onee)


def main() -> None:
    # Validate the placeholder hasn't been left unchanged
    if not MY_FACEBOOK_2FA_SECRET or MY_FACEBOOK_2FA_SECRET == "YOUR_SECRET_HERE":
        print("  ❌  You must edit insert_2fa_secret.py and replace")
        print('     MY_FACEBOOK_2FA_SECRET = "YOUR_SECRET_HERE"')
        print("     with your actual TOTP seed from Facebook.\n")
        print("     Facebook → Settings → Security and Login →")
        print("     Two-Factor Authentication → copy the alphanumeric key.")
        return

    # Clean the input: strip whitespace, remove hyphens/spaces, uppercase
    cleaned = MY_FACEBOOK_2FA_SECRET.replace(" ", "").replace("-", "").upper()

    db = DatabaseManager("farm.db")

    # Validate the account exists
    account = db.get_account(ACCOUNT_ID)
    if account is None:
        print(f"  ❌  Account id={ACCOUNT_ID} not found in database.")
        print("     Check your farm.db or adjust ACCOUNT_ID.")
        return

    print(f"  Account:     {account.username}  (id={ACCOUNT_ID})")
    print(f"  Old status:  {account.status}")
    print(f"  Old 2FA:     {'SET' if account.two_factor_secret else 'EMPTY'}")

    # Update both the secret and the status in one call
    db.update_account(
        ACCOUNT_ID,
        two_factor_secret=cleaned,
        status="Active",
        notes="2FA secret configured — automated TOTP ready",
    )

    # Read back to confirm
    updated = db.get_account(ACCOUNT_ID)
    print(f"  New status:  {updated.status}")
    print(f"  New 2FA:     {'SET' if updated.two_factor_secret else 'EMPTY'}")
    print(f"  Secret:      {updated.two_factor_secret[:6]}****  ({len(updated.two_factor_secret)} chars)")

    db.close()

    print("\n" + "=" * 60)
    print("  ✅ [Database Sync] Your Facebook 2FA Secret Key has been")
    print("     encrypted, stored, and the account status is reset to ACTIVE!")
    print("=" * 60)
    print()
    print("  You can now run:  python rerun_farm_test.py")


if __name__ == "__main__":
    main()
