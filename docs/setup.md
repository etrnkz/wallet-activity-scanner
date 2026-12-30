# Setup

[← Back to README](../README.md)

## Install

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Configure

```bash
cp .env.example .env
```

- `TELEGRAM_BOT_TOKEN` — required for `bot.py`
- `ETH_RPC_URL` — optional (falls back to public RPCs if unset)
- `ETHERSCAN_API_KEY` — optional (for deeper counterparty enrichment)

## Run

```bash
# Telegram bot
python bot.py

# Standalone CLI (single wallet)
python wallet_scanner.py --address 0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045

# Standalone CLI (recent blocks -> CSV)
python wallet_scanner.py --blocks 1000 --top 100 --out candidates.csv
```
