#!/usr/bin/env python3
"""Ethereum wallet activity scanner and behavioral classifier."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import math
import os
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, asdict, fields
from typing import Callable, Dict, List, Optional, Set, Tuple

# Ensure safe UTF-8 terminal printing on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import requests
from web3 import Web3
from dotenv import load_dotenv

load_dotenv()

ZERO = "0x0000000000000000000000000000000000000000"

_HTTP = requests.Session()
_PRICE_CACHE: Tuple[float, float] = (0.0, 0.0)
_PRICE_TTL = 60.0

FALLBACK_RPCS = [
    "https://ethereum-rpc.publicnode.com",
    "https://eth.llamarpc.com",
    "https://cloudflare-eth.com",
]


@dataclass
class WalletStats:
    address: str
    balance_eth: float = 0.0
    balance_usd: float = 0.0
    transactions: int = 0
    inbound: int = 0
    outbound: int = 0
    unique_counterparties: int = 0
    inbound_volume_eth: float = 0.0
    outbound_volume_eth: float = 0.0
    first_seen_block: int = 0
    last_seen_block: int = 0
    activity_score: float = 0.0
    casino_score: float = 0.0
    classification: str = "OTHER ACTIVE"
    reasons: str = ""
    is_contract: bool = False


def get_web3_instance(rpc_url: Optional[str] = None) -> Web3:
    """Connect to Ethereum via custom RPC or fallback public nodes."""
    candidates = []
    if rpc_url and "YOUR_KEY" not in rpc_url:
        candidates.append(rpc_url)
    env_rpc = os.getenv("ETH_RPC_URL")
    if env_rpc and "YOUR_KEY" not in env_rpc:
        candidates.append(env_rpc)
    candidates.extend(FALLBACK_RPCS)

    for url in candidates:
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 15}))
            if w3.is_connected():
                return w3
        except Exception:
            continue

    raise ConnectionError("Could not connect to any Ethereum RPC provider.")


def checksum(w3: Web3, address: str) -> str:
    return w3.to_checksum_address(address)


def get_eth_price() -> float:
    """Fetch ETH/USD price from CoinGecko with a 60s in-memory cache."""
    global _PRICE_CACHE
    cached_price, cached_at = _PRICE_CACHE
    now = time.monotonic()
    if cached_price > 0 and (now - cached_at) < _PRICE_TTL:
        return cached_price
    try:
        r = _HTTP.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": "ethereum", "vs_currencies": "usd"},
            timeout=10,
        )
        r.raise_for_status()
        price = float(r.json()["ethereum"]["usd"])
        _PRICE_CACHE = (price, now)
        return price
    except Exception:
        return cached_price


def get_block_range(w3: Web3, blocks: int) -> Tuple[int, int]:
    latest = w3.eth.block_number
    count = max(1, int(blocks))
    start = max(0, latest - count + 1)
    return start, latest


def scan_blocks(
    w3: Web3,
    start: int,
    end: int,
    max_blocks: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, WalletStats]:
    """Collect ordinary ETH transfer activity from block transaction lists."""
    stats: Dict[str, WalletStats] = {}
    counterparties: Dict[str, Set[str]] = defaultdict(set)
    addr_cache: Dict[str, str] = {}

    def _norm(addr: str) -> str:
        cached = addr_cache.get(addr)
        if cached is None:
            cached = checksum(w3, addr)
            addr_cache[addr] = cached
        return cached

    total = end - start + 1
    if total > max_blocks:
        start = end - max_blocks + 1
        total = max_blocks

    for n, block_no in enumerate(range(start, end + 1), 1):
        try:
            block = w3.eth.get_block(block_no, full_transactions=True)
        except Exception:
            continue

        for tx in block.transactions:
            raw_from = tx.get("from")
            receiver = tx.get("to")
            if not raw_from or receiver is None:
                continue
            sender = _norm(raw_from)
            receiver = _norm(receiver)

            if sender == ZERO or receiver == ZERO:
                continue

            try:
                value_eth = float(w3.from_wei(tx["value"], "ether"))
            except Exception:
                value_eth = 0.0

            for addr in (sender, receiver):
                if addr not in stats:
                    stats[addr] = WalletStats(address=addr)

            stats[sender].transactions += 1
            stats[sender].outbound += 1
            stats[sender].outbound_volume_eth += value_eth
            stats[sender].last_seen_block = max(
                stats[sender].last_seen_block, block_no
            )
            if stats[sender].first_seen_block == 0:
                stats[sender].first_seen_block = block_no

            stats[receiver].transactions += 1
            stats[receiver].inbound += 1
            stats[receiver].inbound_volume_eth += value_eth
            stats[receiver].last_seen_block = max(
                stats[receiver].last_seen_block, block_no
            )
            if stats[receiver].first_seen_block == 0:
                stats[receiver].first_seen_block = block_no

            counterparties[sender].add(receiver)
            counterparties[receiver].add(sender)

        if progress_callback:
            progress_callback(n, total)
        elif n % 50 == 0 or n == total:
            print(f"\rScanned {n}/{total} blocks", end="", flush=True)

    if not progress_callback:
        print()

    for address, item in stats.items():
        item.unique_counterparties = len(counterparties[address])

    return stats


def get_balances(w3: Web3, stats: Dict[str, WalletStats], price: float, max_workers: int = 8):
    items = list(stats.values())
    if not items:
        return

    def _fetch(item: WalletStats):
        try:
            wei = w3.eth.get_balance(item.address)
            item.balance_eth = float(w3.from_wei(wei, "ether"))
            item.balance_usd = item.balance_eth * price
        except Exception:
            pass

    if len(items) == 1:
        _fetch(items[0])
        return
    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
        list(pool.map(_fetch, items))


def _safe_nonneg(value: float) -> float:
    return value if math.isfinite(value) and value > 0 else 0.0


def score_wallet(item: WalletStats):
    """Activity score (0-100) and Casino-like behavior heuristics (0-80)."""
    tx_points = min(30.0, _safe_nonneg(float(item.transactions)) / 50)
    cp_points = min(25.0, _safe_nonneg(float(item.unique_counterparties)) / 20)
    flow_points = min(
        25.0,
        _safe_nonneg(float(item.inbound_volume_eth)) / 10
        + _safe_nonneg(float(item.outbound_volume_eth)) / 10,
    )
    balance_points = min(20.0, _safe_nonneg(float(item.balance_eth)) / 10)
    item.activity_score = round(
        max(0.0, min(100.0, tx_points + cp_points + flow_points + balance_points)), 2
    )

    score = 0.0
    reasons = []

    ratio = 0.0
    if item.inbound > 0:
        ratio = item.outbound / item.inbound

    if item.unique_counterparties >= 50:
        score += 20
        reasons.append("many counterparties (>=50)")
    elif item.unique_counterparties >= 20:
        score += 12
        reasons.append("multiple counterparties (>=20)")

    if item.transactions >= 500:
        score += 20
        reasons.append("high transaction frequency (>=500)")
    elif item.transactions >= 150:
        score += 12
        reasons.append("elevated transaction frequency (>=150)")

    if item.inbound >= 50 and item.outbound >= 50:
        score += 20
        reasons.append("heavy two-way flow")

    if 0.5 <= ratio <= 2.0 and item.inbound_volume_eth > 0:
        score += 10
        reasons.append("balanced in/out ratio")

    if item.activity_score >= 70:
        score += 10
        reasons.append("very high overall activity")

    item.casino_score = round(min(100, score), 2)

    if item.casino_score >= 70:
        item.classification = "CASINO CANDIDATE"
    elif item.casino_score >= 45:
        item.classification = "HIGH-ACTIVITY / POSSIBLE SERVICE"
    elif item.activity_score >= 55:
        item.classification = "HIGH ACTIVITY"
    else:
        item.classification = "OTHER ACTIVE"

    item.reasons = "; ".join(reasons) if reasons else "limited behavioral signals"


def inspect_single_wallet(
    w3: Web3,
    address: str,
    price: Optional[float] = None,
    etherscan_api_key: Optional[str] = None,
) -> WalletStats:
    """Inspect and score a single wallet on-demand."""
    c_addr = checksum(w3, address)
    if price is None or price <= 0:
        price = get_eth_price()

    stats = WalletStats(address=c_addr)

    try:
        code = w3.eth.get_code(c_addr)
        stats.is_contract = len(code) > 0
    except Exception:
        stats.is_contract = False

    try:
        wei = w3.eth.get_balance(c_addr)
        stats.balance_eth = float(w3.from_wei(wei, "ether"))
        stats.balance_usd = round(stats.balance_eth * price, 2)
    except Exception:
        pass

    try:
        nonce = w3.eth.get_transaction_count(c_addr)
        stats.outbound = nonce
        stats.transactions = nonce
    except Exception:
        pass

    api_key = etherscan_api_key or os.getenv("ETHERSCAN_API_KEY")
    if api_key and api_key != "YOUR_KEY":
        try:
            url = "https://api.etherscan.io/v2/api"
            params = {
                "chainid": 1,
                "module": "account",
                "action": "txlist",
                "address": c_addr,
                "startblock": 0,
                "endblock": 99999999,
                "page": 1,
                "offset": 100,
                "sort": "desc",
                "apikey": api_key,
            }
            r = _HTTP.get(url, params=params, timeout=10)
            if r.status_code == 200:
                res = r.json()
                if res.get("status") == "1" and isinstance(res.get("result"), list):
                    txs = res["result"]
                    stats.transactions = max(stats.transactions, len(txs))
                    c_addr_lower = c_addr.lower()
                    counterparties = set()
                    inb = 0
                    outb = 0
                    inb_vol = 0.0
                    outb_vol = 0.0

                    for t in txs:
                        from_addr = t.get("from", "").lower()
                        to_addr = t.get("to", "").lower()
                        val = float(w3.from_wei(int(t.get("value") or 0), "ether"))

                        if to_addr == c_addr_lower:
                            inb += 1
                            inb_vol += val
                            if from_addr:
                                counterparties.add(from_addr)
                        elif from_addr == c_addr_lower:
                            outb += 1
                            outb_vol += val
                            if to_addr:
                                counterparties.add(to_addr)

                    stats.inbound = inb
                    stats.outbound = max(stats.outbound, outb)
                    stats.inbound_volume_eth = round(inb_vol, 4)
                    stats.outbound_volume_eth = round(outb_vol, 4)
                    stats.unique_counterparties = len(counterparties)
        except Exception:
            pass

    score_wallet(stats)
    return stats


def write_csv(path: str, rows: List[WalletStats]):
    fieldnames = [f.name for f in fields(WalletStats)]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--blocks", type=int, default=1000, help="Number of recent blocks to scan")
    parser.add_argument("--top", type=int, default=100, help="Number of wallets to output")
    parser.add_argument("--min-tx", type=int, default=20, help="Minimum transactions to keep")
    parser.add_argument("--out", default="wallet_candidates.csv", help="CSV output path")
    parser.add_argument("--address", type=str, default="", help="Inspect a single address directly")
    args = parser.parse_args()

    w3 = get_web3_instance()
    print(f"Connected to Ethereum RPC. Latest block: {w3.eth.block_number}")
    price = get_eth_price()
    print(f"ETH price: ${price:,.2f}" if price else "ETH price unavailable")

    if args.address:
        stats = inspect_single_wallet(w3, args.address, price)
        print("\nWALLET INSPECTION")
        print("-" * 80)
        print(f"Address:        {stats.address}")
        print(f"Type:           {'Contract' if stats.is_contract else 'EOA (Wallet)'}")
        print(f"Balance:        {stats.balance_eth:.4f} ETH (${stats.balance_usd:,.2f})")
        print(f"Transactions:   {stats.transactions}")
        print(f"Counterparties: {stats.unique_counterparties}")
        print(f"Activity Score: {stats.activity_score}/100")
        print(f"Casino Score:   {stats.casino_score}/100")
        print(f"Classification: {stats.classification}")
        print(f"Reasons:        {stats.reasons}")
        return

    start, end = get_block_range(w3, args.blocks)
    print(f"Scanning blocks {start} -> {end}")

    stats = scan_blocks(w3, start, end, args.blocks)
    stats = {a: s for a, s in stats.items() if s.transactions >= args.min_tx}

    get_balances(w3, stats, price)

    for item in stats.values():
        score_wallet(item)

    rows = sorted(
        stats.values(),
        key=lambda x: (x.casino_score, x.activity_score, x.balance_usd),
        reverse=True,
    )[: args.top]

    if rows:
        write_csv(args.out, rows)

        print("\nTOP CANDIDATES")
        print("-" * 120)
        print(
            f"{'Address':42} {'Balance':>14} {'Txns':>7} "
            f"{'Activity':>9} {'Casino':>8}  Classification"
        )
        print("-" * 120)
        for x in rows:
            print(
                f"{x.address:42} "
                f"{x.balance_eth:10.4f} ETH "
                f"{x.transactions:7d} "
                f"{x.activity_score:9.1f} "
                f"{x.casino_score:8.1f}  "
                f"{x.classification}"
            )

        print(f"\nSaved: {args.out}")
    else:
        print("\nNo candidates matched filters (CSV not written).")


if __name__ == "__main__":
    main()
