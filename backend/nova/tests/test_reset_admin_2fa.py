"""Regression test for the local admin 2FA recovery command."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import auth

SCRIPT = Path(__file__).parent.parent / "scripts" / "reset_admin_2fa.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("reset_admin_2fa", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_reset_clears_totp_and_recovery_hashes(test_engine, monkeypatch):
    maker = async_sessionmaker(test_engine, expire_on_commit=False)
    async with maker() as setup:
        setup.add(
            auth.User(
                username="resetadmin",
                password=auth.get_password_hash("testpass123"),
                two_factor_enabled=True,
                two_factor_secret="JBSWY3DPEHPK3PXP",
                two_factor_recovery_hashes="hash-one,hash-two",
            )
        )
        await setup.commit()

    module = _load_script()
    monkeypatch.setattr(module, "AsyncSessionLocal", maker)
    assert await module.reset("resetadmin", assume_yes=True) == 0

    async with maker() as verify:
        refreshed = (await verify.execute(select(auth.User).where(auth.User.username == "resetadmin"))).scalar_one()
        assert refreshed.two_factor_enabled is False
        assert refreshed.two_factor_secret is None
        assert refreshed.two_factor_recovery_hashes is None


async def test_reset_unknown_user_returns_failure(test_engine, monkeypatch):
    module = _load_script()
    monkeypatch.setattr(module, "AsyncSessionLocal", async_sessionmaker(test_engine, expire_on_commit=False))
    assert await module.reset("missing-admin", assume_yes=True) == 1
