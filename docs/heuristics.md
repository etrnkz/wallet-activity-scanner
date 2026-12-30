# Heuristics

[← Back to README](../README.md)

- **Activity Score (0–100)**: Combines transaction count (max 30), unique counterparties (max 25), ETH flow volume (max 25), and balance (max 20).
- **Casino / Service Score (0–80, normalized cap 100)**:
  - Counterparties ≥ 20 (+12) or ≥ 50 (+20)
  - Transactions ≥ 150 (+12) or ≥ 500 (+20)
  - Heavy two-way flow: inbound ≥ 50 and outbound ≥ 50 (+20)
  - Balanced flow ratio: `0.5 <= outbound / inbound <= 2.0` (+10)
  - Activity score ≥ 70 (+10)
- **Classifications**: `CASINO CANDIDATE` (≥ 70), `HIGH-ACTIVITY / POSSIBLE SERVICE` (≥ 45), `HIGH ACTIVITY` (activity ≥ 55), `OTHER ACTIVE`.

*Heuristics match behavioral patterns and are not definitive proof of entity identity.*
