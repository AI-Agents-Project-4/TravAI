"""Shared test setup. Every test gets its own empty Geoapify credit ledger, so tests never read or write the real
credit_ledger.jsonl (and never see today's real spend)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _isolated_credit_ledger(tmp_path, monkeypatch):
    from research import credit_ledger
    monkeypatch.setattr(credit_ledger, "LEDGER_PATH", str(tmp_path / "credit_ledger.jsonl"))
