"""Unit tests for wallet_activity_scanner."""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import wallet_scanner as ws  # noqa: E402


def test_score_wallet_casino_candidate():
    item = ws.WalletStats(
        address="0xabc",
        balance_eth=200.0,
        transactions=600,
        inbound=250,
        outbound=300,
        unique_counterparties=80,
        inbound_volume_eth=500.0,
        outbound_volume_eth=450.0,
    )
    ws.score_wallet(item)
    assert item.activity_score == 61.0
    assert item.casino_score == 70.0
    assert item.classification == "CASINO CANDIDATE"
    assert "many counterparties" in item.reasons


def test_score_wallet_other_active():
    item = ws.WalletStats(address="0xdef", balance_eth=0.5, transactions=3, inbound=1, outbound=2)
    ws.score_wallet(item)
    assert item.classification == "OTHER ACTIVE"
    assert item.reasons == "limited behavioral signals"


def test_score_wallet_clamps_negative_inputs():
    item = ws.WalletStats(address="0xneg", balance_eth=-10.0, transactions=-5, unique_counterparties=-3)
    ws.score_wallet(item)
    assert item.activity_score == 0.0


def test_bot_imports_without_network():
    import bot
    card = bot.format_wallet_card(ws.WalletStats(address="0xabc", balance_eth=1.0), 3000.0)
    assert "0xabc" in card


def test_score_wallet_handles_nan_inf():
    item = ws.WalletStats(address="0xnan", balance_eth=float("nan"), inbound_volume_eth=float("inf"))
    ws.score_wallet(item)
    assert item.activity_score == 0.0
    assert item.casino_score == 0.0


def test_get_block_range_clamps_non_positive():
    class FakeEth:
        block_number = 500

    class FakeW3:
        eth = FakeEth()

    assert ws.get_block_range(FakeW3(), 0) == (500, 500)
    assert ws.get_block_range(FakeW3(), -10) == (500, 500)


def test_write_csv(tmp_path):
    out = tmp_path / "wallets.csv"
    row = ws.WalletStats(address="0x123", balance_eth=1.5, transactions=10)
    ws.write_csv(str(out), [row])
    with open(out, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["address"] == "0x123"


def test_db_watchlist_crud(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    assert db.add_to_watchlist(1, "0xAbC", label="Hot", balance_eth=2.5) is True
    wl = db.get_user_watchlist(1)
    assert len(wl) == 1 and wl[0]["address"] == "0xabc" and wl[0]["label"] == "Hot"

    db.update_wallet_balance(1, "0xabc", 4.0)
    subs = db.get_subscribers_for_address("0xABC")
    assert subs[0]["last_balance_eth"] == 4.0
    assert db.get_all_unique_tracked_addresses() == ["0xabc"]

    assert db.remove_from_watchlist(1, "0xabc") is True
    assert db.get_user_watchlist(1) == []
