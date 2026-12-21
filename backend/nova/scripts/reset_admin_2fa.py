#!/usr/bin/env python
"""Clear an admin's TOTP 2FA after loss of both authenticator and recovery codes.

This is deliberately a local/operator command, not an HTTP endpoint: whoever
can run it already has database access. It requires an explicit confirmation
and clears the enabled flag, the TOTP seed, and every recovery-code hash.
"""

import argparse
import asyncio
import sys

from sqlalchemy import select

sys.path.insert(0, ".")
from app import auth
from app.core.database import AsyncSessionLocal


async def reset(username: str, assume_yes: bool) -> int:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(auth.User).where(auth.User.username == username))).scalar_one_or_none()
        if user is None:
            print(f"Admin {username!r} not found", file=sys.stderr)
            return 1
        if not assume_yes:
            answer = input(f"Clear TOTP 2FA for admin {username!r}? Existing sessions are not revoked. [y/N] ")
            if answer.strip().lower() not in {"y", "yes"}:
                print("Aborted")
                return 1
        user.two_factor_enabled = False
        user.two_factor_secret = None
        user.two_factor_recovery_hashes = None
        await db.commit()
    print(f"TOTP 2FA cleared for admin {username!r}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", help="admin login username")
    parser.add_argument("--yes", action="store_true", help="skip the interactive confirmation")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(reset(args.username, args.yes)))


if __name__ == "__main__":
    main()
