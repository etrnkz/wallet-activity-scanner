# wallet-activity-scanner

Ethereum wallet activity scanner and Telegram bot for ranking active wallets, tracking balance changes, and classifying high-frequency/service patterns.

[Setup](./docs/setup.md) · [Commands](./docs/commands.md) · [Heuristics](./docs/heuristics.md)

## Features

- **Instant Wallet Scan**: Inspect any Ethereum address via `/scan <0x...>` or by pasting it directly.
- **Behavioral Classifier**: Activity (0–100) and casino/service heuristic scoring using counterparties, frequency, and two-way flow.
- **Block Hunter (`/hunt`)**: Scans recent blocks, ranks top active wallets, and exports CSV.
- **Watchlist Alerts (`/track`)**: SQLite-backed background monitoring with Telegram balance-change alerts.
- **Live Gas & Price (`/gas`, `/price`)**: Real-time ETH/USD price, block height, and base gas fee.
- **RPC Fallback**: Uses `ETH_RPC_URL` or falls back automatically to public RPCs.
