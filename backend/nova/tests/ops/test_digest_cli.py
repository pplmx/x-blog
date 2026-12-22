"""Digest CLI command parsing and dispatch tests."""

from __future__ import annotations

import json

from app import digest_cli


class _FakeSession:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *args):
        return False


def _patch_cli(monkeypatch):
    calls: list[tuple[str, bool]] = []

    async def fake_weekly(_db, *, dry_run=False):
        calls.append(("weekly", dry_run))
        return {"job": "weekly", "dry_run": dry_run}

    async def fake_recap(_db, *, dry_run=False):
        calls.append(("recap", dry_run))
        return {"job": "recap", "dry_run": dry_run}

    monkeypatch.setattr(digest_cli, "AsyncSessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(digest_cli, "send_weekly_digest", fake_weekly)
    monkeypatch.setattr(digest_cli, "send_monthly_reading_recap", fake_recap)
    return calls


def test_cli_defaults_to_weekly_digest(monkeypatch, capsys):
    calls = _patch_cli(monkeypatch)
    assert digest_cli.main([]) == 0
    assert calls == [("weekly", False)]
    assert json.loads(capsys.readouterr().out) == {"job": "weekly", "dry_run": False}


def test_cli_runs_weekly_digest_with_dry_run(monkeypatch, capsys):
    calls = _patch_cli(monkeypatch)
    assert digest_cli.main(["send-weekly", "--dry-run"]) == 0
    assert calls == [("weekly", True)]
    assert json.loads(capsys.readouterr().out) == {"job": "weekly", "dry_run": True}


def test_cli_runs_monthly_recap_with_dry_run(monkeypatch, capsys):
    calls = _patch_cli(monkeypatch)
    assert digest_cli.main(["send-monthly-recap", "--dry-run"]) == 0
    assert calls == [("recap", True)]
    assert json.loads(capsys.readouterr().out) == {"job": "recap", "dry_run": True}
