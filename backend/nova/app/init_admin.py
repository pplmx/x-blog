from __future__ import annotations

import asyncio
import os
import warnings

from sqlalchemy import select

from app.auth import ROLE_SUPERUSER, User, get_password_hash, new_token_version
from app.core.config import is_development
from app.core.database import AsyncSessionLocal, Base, engine

DEV_ADMIN_PASSWORD = "admin123"


async def create_admin() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    admin_password = os.getenv("ADMIN_PASSWORD")
    if not admin_password:
        if not is_development():
            raise RuntimeError(
                "ADMIN_PASSWORD is not set. Refusing to create an admin account with a "
                "publicly known default password outside development. Set ADMIN_PASSWORD, "
                "or set APP_ENV=development to use the dev default."
            )
        admin_password = DEV_ADMIN_PASSWORD
        warnings.warn(
            f"ADMIN_PASSWORD not set. Using the DEVELOPMENT-only default '{DEV_ADMIN_PASSWORD}'. "
            "Never run production with APP_ENV=development.",
            stacklevel=2,
        )

    async with AsyncSessionLocal() as db:
        existing = (await db.scalars(select(User).where(User.username == "admin"))).first()

        if not existing:
            admin = User(
                username="admin",
                password=get_password_hash(admin_password),
                role=ROLE_SUPERUSER,
                is_superuser=True,
                token_version=new_token_version(),
            )
            db.add(admin)
            await db.commit()
            if is_development():
                print(f"Admin user created: admin / {admin_password}")
            else:
                print("Admin user created: admin")
            print("WARNING: Please change this password immediately after first login!")
        else:
            print("Admin user already exists")


if __name__ == "__main__":
    asyncio.run(create_admin())
