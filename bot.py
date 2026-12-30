#!/usr/bin/env python3
"""
Wallet Activity Scanner Telegram Bot
=====================================
A high-performance Telegram bot for scanning, classifying, and monitoring
Ethereum wallet activities, whale transactions, and potential casino/service addresses.

Commands:
    /start              - Welcome menu & dashboard
    /help               - Guide and list of commands
    /scan <address>     - Deep scan & classification for an Ethereum wallet
    /hunt [blocks]      - Scan recent blocks for high-activity & casino candidates
    /track <addr> [lbl] - Add wallet to background transfer monitor
    /untrack <addr>     - Remove wallet from watchlist
    /watchlist          - View your tracked wallets & balances
    /gas, /price        - Live Ethereum network stats and gas
"""

import asyncio
import csv as csv_mod
from dataclasses import asdict
from datetime import datetime, timezone
import html
import io
import logging
import os
import re
import sys

# Ensure safe UTF-8 terminal printing on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from web3 import Web3
from dotenv import load_dotenv
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    constants,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from db import (
    add_to_watchlist,
    get_all_unique_tracked_addresses,
    get_subscribers_for_address,
    get_user_watchlist,
    init_db,
    remove_from_watchlist,
    update_wallet_balance,
)
from wallet_scanner import (
    checksum,
    get_eth_price,
    get_web3_instance,
    inspect_single_wallet,
    scan_blocks,
    score_wallet,
    WalletStats,
)

load_dotenv()

# Setup logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Lazy Web3 initialization (avoids blocking/crashing at import time)
_w3 = None


def get_w3():
    global _w3
    if _w3 is None:
        _w3 = get_web3_instance()
    return _w3


class _LazyW3Proxy:
    def __getattr__(self, name):
        return getattr(get_w3(), name)


w3 = _LazyW3Proxy()

# Regex to detect Ethereum address in raw messages
ETH_ADDR_RE = re.compile(r"\b(0x[a-fA-F0-9]{40})\b")


# ──────────────────────────────────────────────────────────────
# Helper Formatters
# ──────────────────────────────────────────────────────────────

def format_wallet_card(stats: WalletStats, price: float) -> str:
    """Format single wallet inspection card in HTML."""
    badge = "🟢" if stats.casino_score < 45 else ("🟡" if stats.casino_score < 70 else "🔴")
    addr_type = "Contract 📜" if stats.is_contract else "EOA (User Wallet) 👤"
    safe_reasons = html.escape(stats.reasons)

    lines = [
        f"<b>🔍 Wallet Analysis</b>",
        f"<code>{stats.address}</code>",
        f"",
        f"<b>Type:</b> {addr_type}",
        f"<b>Balance:</b> <code>{stats.balance_eth:,.4f} ETH</code> (${stats.balance_usd:,.2f})",
        f"<b>Total Outbound Txns:</b> {stats.transactions:,}",
    ]

    if stats.inbound or stats.outbound:
        lines.append(f"<b>Flow:</b> ⬇️ {stats.inbound} in ({stats.inbound_volume_eth:.2f} ETH) | ⬆️ {stats.outbound} out ({stats.outbound_volume_eth:.2f} ETH)")

    if stats.unique_counterparties:
        lines.append(f"<b>Unique Counterparties:</b> {stats.unique_counterparties}")

    lines.extend([
        f"",
        f"<b>Activity Score:</b> <code>{stats.activity_score:.1f}/100</code>",
        f"<b>Casino Probability:</b> <code>{stats.casino_score:.1f}/100</code>",
        f"<b>Classification:</b> {badge} <b>{stats.classification}</b>",
        f"<b>Key Signals:</b> <i>{safe_reasons}</i>",
        f"",
        f"<i>ETH Price: ${price:,.2f}</i>",
    ])
    return "\n".join(lines)


def get_wallet_keyboard(address: str, is_tracked: bool = False) -> InlineKeyboardMarkup:
    """Buttons attached to a wallet inspection result."""
    track_btn = (
        InlineKeyboardButton("❌ Stop Tracking", callback_data=f"untrack_{address}")
        if is_tracked
        else InlineKeyboardButton("⭐ Track Wallet", callback_data=f"track_{address}")
    )
    buttons = [
        [
            track_btn,
            InlineKeyboardButton("🔄 Refresh", callback_data=f"scan_{address}"),
        ],
        [
            InlineKeyboardButton(
                "🔗 Etherscan",
                url=f"https://etherscan.io/address/{address}",
            ),
            InlineKeyboardButton(
                "📊 DexScreener",
                url=f"https://dexscreener.com/ethereum/{address}",
            ),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


# ──────────────────────────────────────────────────────────────
# Command Handlers
# ──────────────────────────────────────────────────────────────

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /start command."""
    user = update.effective_user
    price = await asyncio.to_thread(get_eth_price)
    try:
        block_no = await asyncio.to_thread(lambda: get_w3().eth.block_number)
        block_str = f"#{block_no:,}"
    except Exception:
        block_str = "Unavailable"

    safe_name = html.escape(user.first_name or "there")
    text = (
        f"👋 <b>Welcome, {safe_name}!</b>\n\n"
        f"🤖 <b>Wallet Activity & Casino Behavior Scanner</b>\n"
        f"Monitor Ethereum wallets, detect anomalous high-frequency casino/service "
        f"transfers, scan blocks for whales, and set transfer alerts.\n\n"
        f"⚡ <b>Network Status:</b>\n"
        f"• <b>Latest Block:</b> <code>{block_str}</code>\n"
        f"• <b>ETH Price:</b> <code>${price:,.2f}</code>\n\n"
        f"<b>Quick Actions:</b>\n"
        f"• Paste any <code>0x...</code> address to inspect immediately.\n"
        f"• Use the menu below to explore features."
    )

    keyboard = [
        [
            InlineKeyboardButton("🔍 Scan Address", callback_data="prompt_scan"),
            InlineKeyboardButton("📦 Hunt Blocks", callback_data="prompt_hunt"),
        ],
        [
            InlineKeyboardButton("📋 My Watchlist", callback_data="menu_watchlist"),
            InlineKeyboardButton("⛽ Gas & Stats", callback_data="menu_gas"),
        ],
        [
            InlineKeyboardButton("📖 Help Guide", callback_data="menu_help"),
        ],
    ]

    await update.message.reply_html(text, reply_markup=InlineKeyboardMarkup(keyboard))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /help command."""
    help_text = (
        "<b>📖 Wallet Activity Scanner — Help Guide</b>\n\n"
        "<b>Available Commands:</b>\n"
        "• <code>/scan &lt;address&gt;</code> — Full heuristic scan of a wallet\n"
        "• <code>/hunt [blocks]</code> — Scan recent blocks (default 20, max 100) and export CSV\n"
        "• <code>/track &lt;address&gt; [label]</code> — Receive alerts when wallet balance changes\n"
        "• <code>/untrack &lt;address&gt;</code> — Stop monitoring an address\n"
        "• <code>/watchlist</code> — Show all wallets you are monitoring\n"
        "• <code>/gas</code> or <code>/price</code> — Live Ethereum price & base fee\n\n"
        "<b>💡 Pro-Tip:</b>\n"
        "You don't need to type <code>/scan</code> — just send any 40-character Ethereum address directly into the chat!"
    )
    if update.callback_query:
        await update.callback_query.message.edit_text(help_text, parse_mode=constants.ParseMode.HTML)
    else:
        await update.message.reply_html(help_text)


async def scan_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /scan <address> command."""
    if not context.args:
        await update.message.reply_html(
            "⚠️ <b>Usage:</b> <code>/scan 0x1234...</code>\nPlease provide an Ethereum address."
        )
        return

    raw_addr = context.args[0].strip()
    await perform_scan(update, raw_addr)


async def raw_address_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Automatically catches any 0x... address posted in chat."""
    if not update.message or not update.message.text:
        return
    match = ETH_ADDR_RE.search(update.message.text)
    if match:
        addr = match.group(1)
        await perform_scan(update, addr)


async def perform_scan(update: Update, raw_addr: str):
    """Shared scanning logic for command and raw text input."""
    user_id = update.effective_user.id
    status_msg = await update.effective_message.reply_html("⏳ <i>Querying Ethereum blockchain & heuristics...</i>")

    try:
        norm_addr = Web3.to_checksum_address(raw_addr)
    except Exception:
        await status_msg.edit_text(
            "❌ <b>Invalid Ethereum address.</b> Please verify the address format.",
            parse_mode=constants.ParseMode.HTML,
        )
        return

    try:
        price = await asyncio.to_thread(get_eth_price)
        stats = await asyncio.to_thread(inspect_single_wallet, get_w3(), norm_addr, price)

        watchlist = get_user_watchlist(user_id)
        is_tracked = any(w["address"].lower() == norm_addr.lower() for w in watchlist)

        card_html = format_wallet_card(stats, price)
        reply_markup = get_wallet_keyboard(stats.address, is_tracked)

        await status_msg.edit_text(card_html, parse_mode=constants.ParseMode.HTML, reply_markup=reply_markup)
    except Exception as e:
        logger.error(f"Error scanning address {norm_addr}: {e}")
        await status_msg.edit_text(
            f"❌ <b>Scan Error:</b> {html.escape(str(e))}",
            parse_mode=constants.ParseMode.HTML,
        )


async def hunt_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /hunt [blocks] — scans recent blocks for active candidates."""
    num_blocks = 20
    if context.args:
        try:
            num_blocks = max(5, min(100, int(context.args[0])))
        except ValueError:
            num_blocks = 20

    status_msg = await update.effective_message.reply_html(
        f"🔍 <b>Initiating Block Hunt ({num_blocks} blocks)...</b>\n"
        f"<i>Connecting to RPC & fetching transactions...</i>"
    )

    try:
        latest = w3.eth.block_number
        start = max(0, latest - num_blocks + 1)
        price = get_eth_price()

        def on_progress(current, total):
            pass

        stats_dict = await asyncio.to_thread(scan_blocks, w3, start, latest, num_blocks)

        if not stats_dict:
            await status_msg.edit_text("ℹ️ No transactions discovered in scanned blocks.")
            return

        # Fetch balances and score
        await status_msg.edit_text(f"📊 <i>Discovered {len(stats_dict)} wallets. Calculating metrics & scores...</i>", parse_mode=constants.ParseMode.HTML)

        # Filter to active wallets
        active_stats = {a: s for a, s in stats_dict.items() if s.transactions >= 2}
        if not active_stats:
            active_stats = stats_dict

        for item in active_stats.values():
            score_wallet(item)

        sorted_rows = sorted(
            active_stats.values(),
            key=lambda x: (x.casino_score, x.activity_score, x.transactions),
            reverse=True,
        )

        top_candidates = sorted_rows[:8]

        lines = [
            f"🎯 <b>Block Hunt Results ({num_blocks} blocks #{start:,} → #{latest:,})</b>",
            f"<i>Discovered {len(stats_dict):,} wallets | Showing Top Candidates:</i>",
            "",
        ]

        for idx, row in enumerate(top_candidates, 1):
            badge = "🔴" if row.casino_score >= 70 else ("🟡" if row.casino_score >= 45 else "🟢")
            lines.append(
                f"<b>{idx}.</b> <code>{row.address[:10]}...{row.address[-6:]}</code> {badge}\n"
                f"   • Txns: <b>{row.transactions}</b> | Casino Score: <b>{row.casino_score}</b>\n"
                f"   • Class: <i>{row.classification}</i>"
            )

        lines.append("\n📁 <i>Full dataset generated below:</i>")
        result_text = "\n".join(lines)

        # Generate CSV file in memory to send as document
        csv_buffer = io.StringIO()
        writer = csv_mod.DictWriter(csv_buffer, fieldnames=list(asdict(sorted_rows[0]).keys()))
        writer.writeheader()
        for r in sorted_rows:
            writer.writerow(asdict(r))

        csv_bytes = io.BytesIO(csv_buffer.getvalue().encode("utf-8"))
        csv_bytes.name = f"hunt_blocks_{start}_{latest}.csv"

        await status_msg.edit_text(result_text, parse_mode=constants.ParseMode.HTML)
        await update.effective_message.reply_document(
            document=csv_bytes,
            caption=f"📄 Full Hunt Report ({len(sorted_rows)} ranked wallets)",
        )

    except Exception as e:
        logger.error(f"Error in hunt command: {e}")
        await status_msg.edit_text(
            f"❌ <b>Hunt failed:</b> {html.escape(str(e))}",
            parse_mode=constants.ParseMode.HTML,
        )


async def track_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /track <address> [label]."""
    user_id = update.effective_user.id
    if not context.args:
        await update.message.reply_html(
            "⚠️ <b>Usage:</b> <code>/track 0x1234... [optional_label]</code>"
        )
        return

    raw_addr = context.args[0].strip()
    label = " ".join(context.args[1:]).strip() if len(context.args) > 1 else ""

    try:
        norm_addr = Web3.to_checksum_address(raw_addr)
    except Exception:
        await update.message.reply_html("❌ <b>Invalid Ethereum address format.</b>")
        return

    try:
        wei = await asyncio.to_thread(lambda: get_w3().eth.get_balance(norm_addr))
        bal_eth = float(get_w3().from_wei(wei, "ether"))
    except Exception:
        bal_eth = None

    success = add_to_watchlist(user_id, norm_addr, label, bal_eth)
    if success:
        lbl_text = f" as <b>{html.escape(label)}</b>" if label else ""
        bal_text = f"{bal_eth:,.4f} ETH" if bal_eth is not None else "Pending first sync"
        await update.message.reply_html(
            f"✅ <b>Wallet Tracked!</b>\n"
            f"Now monitoring <code>{norm_addr}</code>{lbl_text}.\n"
            f"<b>Current Balance:</b> <code>{bal_text}</code>\n"
            f"<i>You will receive an alert whenever this balance changes.</i>"
        )
    else:
        await update.message.reply_html("❌ Failed to add wallet to watchlist.")


async def untrack_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /untrack <address>."""
    user_id = update.effective_user.id
    if not context.args:
        await update.message.reply_html("⚠️ <b>Usage:</b> <code>/untrack 0x1234...</code>")
        return

    raw_addr = html.escape(context.args[0].strip())
    success = remove_from_watchlist(user_id, context.args[0].strip())
    if success:
        await update.message.reply_html(f"🗑️ Removed <code>{raw_addr}</code> from your watchlist.")
    else:
        await update.message.reply_html(f"ℹ️ Address <code>{raw_addr}</code> was not in your watchlist.")


async def watchlist_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /watchlist."""
    user_id = update.effective_user.id
    wallets = get_user_watchlist(user_id)

    if not wallets:
        msg = (
            "📋 <b>Your Watchlist is Empty!</b>\n\n"
            "Use <code>/track &lt;address&gt; [label]</code> to add wallets to monitor."
        )
        if update.callback_query:
            await update.callback_query.message.edit_text(msg, parse_mode=constants.ParseMode.HTML)
        else:
            await update.message.reply_html(msg)
        return

    price = get_eth_price()
    lines = [f"📋 <b>Your Monitored Wallets ({len(wallets)})</b>\n"]

    for idx, w in enumerate(wallets, 1):
        lbl = f" (<i>{html.escape(w['label'])}</i>)" if w["label"] else ""
        bal = w["last_balance_eth"] or 0.0
        val_usd = bal * price
        lines.append(
            f"<b>{idx}.</b> <code>{w['address']}</code>{lbl}\n"
            f"   • Balance: <code>{bal:,.4f} ETH</code> (${val_usd:,.2f})\n"
        )

    lines.append("<i>Background scanner checks these addresses continuously for balance shifts.</i>")
    text = "\n".join(lines)

    if update.callback_query:
        await update.callback_query.message.edit_text(text, parse_mode=constants.ParseMode.HTML)
    else:
        await update.message.reply_html(text)


async def gas_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /gas or /price."""
    try:
        price = await asyncio.to_thread(get_eth_price)
        block = await asyncio.to_thread(lambda: get_w3().eth.get_block("latest"))
        base_fee_raw = block.get("baseFeePerGas") or 0
        base_fee_gwei = float(get_w3().from_wei(base_fee_raw, "gwei"))
        ts = datetime.fromtimestamp(block.timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        text = (
            f"⛽ <b>Ethereum Network & Gas Stats</b>\n\n"
            f"• <b>ETH Price:</b> <code>${price:,.2f}</code>\n"
            f"• <b>Current Block:</b> <code>#{block.number:,}</code>\n"
            f"• <b>Base Gas Fee:</b> <code>{base_fee_gwei:.2f} Gwei</code>\n"
            f"• <b>Block Timestamp:</b> {ts}\n"
        )
    except Exception as e:
        logger.error(f"Gas command failed: {e}")
        text = f"❌ <b>Network Error:</b> {html.escape(str(e))}"

    if update.callback_query:
        await update.callback_query.message.edit_text(text, parse_mode=constants.ParseMode.HTML)
    else:
        await update.message.reply_html(text)


# ──────────────────────────────────────────────────────────────
# Callback Query Router
# ──────────────────────────────────────────────────────────────

async def button_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle all inline keyboard button presses."""
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "prompt_scan":
        await query.message.reply_html("🔍 <b>Please paste the Ethereum address (0x...) to scan:</b>")
    elif data == "prompt_hunt":
        await query.message.reply_html("📦 <b>Send <code>/hunt 20</code> to hunt across recent 20 blocks!</b>")
    elif data == "menu_watchlist":
        await watchlist_command(update, context)
    elif data == "menu_gas":
        await gas_command(update, context)
    elif data == "menu_help":
        await help_command(update, context)
    elif data.startswith("track_"):
        addr = data.split("track_")[1]
        user_id = query.from_user.id
        try:
            wei = w3.eth.get_balance(checksum(w3, addr))
            bal = float(w3.from_wei(wei, "ether"))
        except Exception:
            bal = 0.0
        add_to_watchlist(user_id, addr, "", bal)
        await query.message.edit_reply_markup(reply_markup=get_wallet_keyboard(addr, is_tracked=True))
        await query.message.reply_html(f"⭐ Added <code>{addr}</code> to your watchlist!")
    elif data.startswith("untrack_"):
        addr = data.split("untrack_")[1]
        user_id = query.from_user.id
        remove_from_watchlist(user_id, addr)
        await query.message.edit_reply_markup(reply_markup=get_wallet_keyboard(addr, is_tracked=False))
        await query.message.reply_html(f"❌ Removed <code>{addr}</code> from your watchlist.")
    elif data.startswith("scan_"):
        addr = data.split("scan_")[1]
        price = get_eth_price()
        stats = await asyncio.to_thread(inspect_single_wallet, w3, checksum(w3, addr), price)
        user_id = query.from_user.id
        watchlist = get_user_watchlist(user_id)
        is_tracked = any(w["address"].lower() == addr.lower() for w in watchlist)
        card_html = format_wallet_card(stats, price)
        await query.message.edit_text(card_html, parse_mode=constants.ParseMode.HTML, reply_markup=get_wallet_keyboard(stats.address, is_tracked))


# ──────────────────────────────────────────────────────────────
# Periodic Background Monitor Job
# ──────────────────────────────────────────────────────────────

async def monitor_tracked_wallets_job(context: ContextTypes.DEFAULT_TYPE):
    """Background task executed every 60 seconds to detect balance shifts."""
    unique_addrs = get_all_unique_tracked_addresses()
    if not unique_addrs:
        return

    price = get_eth_price()

    for addr in unique_addrs:
        try:
            c_addr = checksum(w3, addr)
            wei = w3.eth.get_balance(c_addr)
            current_bal = float(w3.from_wei(wei, "ether"))

            subscribers = get_subscribers_for_address(c_addr)
            for sub in subscribers:
                if not sub.get("notifications_enabled", 1):
                    update_wallet_balance(sub["user_id"], c_addr, current_bal)
                    continue
                prev_bal = sub["last_balance_eth"]
                if prev_bal is None:
                    update_wallet_balance(sub["user_id"], c_addr, current_bal)
                    continue
                min_change = sub.get("alert_min_eth_change", 0.001)

                diff = current_bal - prev_bal
                if abs(diff) >= min_change:
                    sign = "+" if diff > 0 else ""
                    usd_val = abs(diff) * price
                    label_str = f" ({html.escape(sub['label'])})" if sub["label"] else ""

                    alert_text = (
                        f"🚨 <b>Wallet Transfer Alert!</b>\n\n"
                        f"<b>Address:</b> <code>{c_addr}</code>{label_str}\n"
                        f"<b>Balance Change:</b> <code>{sign}{diff:,.4f} ETH</code> (~${usd_val:,.2f})\n"
                        f"<b>New Balance:</b> <code>{current_bal:,.4f} ETH</code> (${current_bal * price:,.2f})\n\n"
                        f"<a href='https://etherscan.io/address/{c_addr}'>View on Etherscan ↗</a>"
                    )

                    try:
                        await context.bot.send_message(
                            chat_id=sub["user_id"],
                            text=alert_text,
                            parse_mode=constants.ParseMode.HTML,
                            disable_web_page_preview=True,
                        )
                        update_wallet_balance(sub["user_id"], c_addr, current_bal)
                    except Exception as err:
                        logger.warning(f"Failed to alert user {sub['user_id']}: {err}")
                elif prev_bal == 0.0 and current_bal > 0.0:
                    update_wallet_balance(sub["user_id"], c_addr, current_bal)

        except Exception as e:
            logger.warning(f"Error checking address {addr}: {e}")


# ──────────────────────────────────────────────────────────────
# Application Initialization
# ──────────────────────────────────────────────────────────────

def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token or token == "YOUR_TELEGRAM_BOT_TOKEN":
        print("=" * 60)
        print("⚠️  TELEGRAM_BOT_TOKEN is not configured!")
        print("Please set TELEGRAM_BOT_TOKEN in your .env file.")
        print("Example: TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrsTUVwxyz")
        print("=" * 60)
        return

    # Init SQLite DB
    init_db()

    # Build Application
    app = Application.builder().token(token).build()

    # Register handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("scan", scan_command))
    app.add_handler(CommandHandler("hunt", hunt_command))
    app.add_handler(CommandHandler("track", track_command))
    app.add_handler(CommandHandler("untrack", untrack_command))
    app.add_handler(CommandHandler("watchlist", watchlist_command))
    app.add_handler(CommandHandler("gas", gas_command))
    app.add_handler(CommandHandler("price", gas_command))

    # Catch inline button interactions
    app.add_handler(CallbackQueryHandler(button_callback_handler))

    # Catch raw 0x... address messages directly in chat
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, raw_address_handler))

    # Schedule background wallet monitor job (runs every 60s)
    if app.job_queue:
        app.job_queue.run_repeating(monitor_tracked_wallets_job, interval=60, first=15)
        logger.info("Background wallet monitoring job scheduled (60s interval).")

    print("\n[+] Wallet Activity Scanner Telegram Bot is running!")
    print("[+] Press Ctrl+C to stop.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
