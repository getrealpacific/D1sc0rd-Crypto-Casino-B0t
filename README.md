# 🎰 Discord Crypto Casino Bot

A production-ready, fully asynchronous Discord casino bot supporting BTC, LTC, and SOL.
Built with Python 3.12, discord.py 2.x, asyncpg, and PostgreSQL.

---

## ✨ Features

| Category | Features |
|---|---|
| **Games** | Dice, Coinflip, Blackjack (interactive), Roulette |
| **Crypto** | BTC, LTC, SOL deposits & withdrawals |
| **Fairness** | Provably fair HMAC-SHA256 system with seed rotation |
| **Wallet** | HD address derivation, multi-wallet house system |
| **Accounting** | Profit/reserve/payout/loss wallets, full ledger |
| **Security** | Rate limiting, ban system, audit log, double-spend guard |
| **Admin** | Full admin panel via slash commands |
| **Referrals** | Referral code system with bonuses |

---

## 📁 Project Structure

```
casino_bot/
├── bot/
│   ├── main.py                  # Entry point
│   ├── config.py                # Centralised env-var config
│   ├── cogs/
│   │   ├── general.py           # /balance /deposit /history /seed /verify /referral /leaderboard /stats
│   │   ├── wallet.py            # /withdraw /cancelwithdrawal
│   │   ├── admin.py             # /admin * (full admin panel)
│   │   └── games/
│   │       ├── dice.py          # /dice
│   │       ├── coinflip.py      # /coinflip
│   │       ├── blackjack.py     # /blackjack (interactive buttons)
│   │       └── roulette.py      # /roulette
│   ├── database/
│   │   ├── schema.sql           # Full PostgreSQL schema
│   │   └── models.py            # asyncpg query helpers
│   ├── services/
│   │   ├── house_wallet.py      # House wallet accounting engine
│   │   ├── wallet_service.py    # Deposit / withdrawal orchestration
│   │   └── crypto_service.py   # Background blockchain monitor
│   ├── wallets/
│   │   ├── base.py              # Abstract wallet + HD derivation
│   │   ├── btc.py               # Bitcoin (BlockCypher API)
│   │   ├── ltc.py               # Litecoin (BlockCypher API)
│   │   └── sol.py               # Solana (JSON-RPC)
│   └── utils/
│       ├── provably_fair.py     # HMAC-SHA256 fair RNG
│       ├── security.py          # Rate limiter, anti-abuse
│       └── helpers.py           # Embed builders, pagination
├── requirements.txt
├── .env.example
├── docker-compose.yml
└── Dockerfile
```

---

## 🚀 Quick Start (Local)

### 1. Prerequisites
- Python 3.12+
- PostgreSQL 14+
- A Discord Bot Token — [Discord Developer Portal](https://discord.com/developers/applications)
- BlockCypher API token — [blockcypher.com](https://accounts.blockcypher.com/) (free tier works)

### 2. Clone & install
```bash
git clone https://github.com/yourrepo/casino-bot
cd casino-bot
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure
```bash
cp .env.example .env
# Open .env and fill in all values
nano .env
```

### 4. Create the database
```bash
psql -U postgres -c "CREATE USER casino WITH PASSWORD 'securepassword';"
psql -U postgres -c "CREATE DATABASE casino_db OWNER casino;"
# The schema is applied automatically on first bot start
```

### 5. Run the bot
```bash
cd bot
python main.py
```

---

## 🐳 Docker Deployment

```bash
cp .env.example .env
# Edit .env with your values
nano .env

# Start everything
docker-compose up -d

# View logs
docker-compose logs -f bot
```

---

## ⚙️ Configuration Reference

| Variable | Description | Default |
|---|---|---|
| `DISCORD_TOKEN` | Bot token | **required** |
| `APPLICATION_ID` | Bot application ID | **required** |
| `GUILD_ID` | Limit commands to one server (blank = global) | — |
| `ADMIN_ROLE_ID` | Role that can use `/admin` | — |
| `LOG_CHANNEL_ID` | Channel for deposit/withdrawal alerts | — |
| `DATABASE_URL` | PostgreSQL connection string | **required** |
| `BLOCKCYPHER_TOKEN` | BlockCypher API key | — |
| `SOLANA_RPC_URL` | Solana RPC endpoint | mainnet |
| `HD_WALLET_MNEMONIC` | BIP-39 seed for address derivation | **required** |
| `MIN_BET` | Minimum bet | `0.00001` |
| `MAX_BET` | Maximum bet | `1.0` |
| `MIN_WITHDRAWAL` | Minimum withdrawal | `0.0001` |
| `HOUSE_EDGE` | House edge fraction | `0.02` (2%) |
| `MONITOR_INTERVAL` | Deposit scan interval (seconds) | `60` |
| `BTC_CONFIRMATIONS` | Required BTC confirmations | `1` |

---

## 🎮 Slash Commands

### User Commands
| Command | Description |
|---|---|
| `/balance` | View your balances across all currencies |
| `/deposit <currency>` | Get your deposit address |
| `/withdraw <currency> <amount> <address>` | Request a withdrawal |
| `/cancelwithdrawal <id>` | Cancel a pending withdrawal |
| `/history [type] [game]` | View bet / deposit / withdrawal history |
| `/stats` | Personal gambling statistics |
| `/leaderboard` | Top players by wagered amount |
| `/seed [action]` | View / rotate / set provably fair seeds |
| `/verify <bet_id>` | Cryptographically verify a past bet |
| `/referral [code]` | View your referral code or claim one |

### Games
| Command | Description |
|---|---|
| `/dice <currency> <amount> over\|under <target>` | Roll d100 |
| `/coinflip <currency> <amount> heads\|tails` | Flip a coin |
| `/blackjack <currency> <amount>` | Interactive blackjack |
| `/roulette <currency> <amount> <bet_type> [number]` | Spin the wheel |

### Admin Commands (`/admin`)
| Command | Description |
|---|---|
| `/admin balance <user>` | View any user's balance |
| `/admin creditbalance <user> <currency> <amount>` | Manual credit |
| `/admin debitbalance <user> <currency> <amount>` | Manual debit |
| `/admin ban <user> <reason>` | Ban a user |
| `/admin unban <user>` | Unban a user |
| `/admin withdrawals` | List pending withdrawals |
| `/admin approvewd <id>` | Approve a withdrawal |
| `/admin walletset <type> <currency> <address>` | Set house wallet address |
| `/admin housestats <currency>` | House wallet balances & profit |
| `/admin auditlog` | Recent audit entries |
| `/admin setconfig <key> <value>` | Runtime config update |
| `/admin topup <currency>` | Move profit → payout wallet |
| `/admin reload <cog>` | Hot-reload a cog |

---

## 🏦 House Wallet System

Four internal wallet buckets per currency:

| Wallet | Purpose |
|---|---|
| **profit** | Accumulated casino profit from lost bets |
| **reserve** | Operational reserve (20% of deposits) |
| **payout** | Liquidity pool for paying winners |
| **loss** | Mirror ledger of player losses (audit only) |

**When a player loses:** bet amount → `loss` wallet + `profit` wallet  
**When a player wins:** payout drawn from `payout` wallet  
**On deposit:** 80% → `payout`, 20% → `reserve`

All transfers are recorded in `house_ledger` for full auditability.

---

## 🔐 Provably Fair System

Every bet outcome is derived via **HMAC-SHA256**:
```
HMAC-SHA256(server_seed, "{client_seed}:{nonce}")
```

1. Before play: **server_seed_hash** is shown (SHA256 of server seed)
2. After play: **server_seed** is revealed — anyone can verify it matches the hash
3. Use `/verify <bet_id>` to check any past bet
4. Use `/seed rotate` to get a new seed pair (reveals previous server seed)

---

## 🔒 Security Notes

- All bets use database transactions with row-level locking
- Double-spend guard prevents duplicate deposit credits
- Per-user sliding-window rate limiter on all game commands
- Withdrawal cooldown (60s default) prevents rapid draining
- Admin actions logged to `audit_log` table
- Ban system blocks all casino interactions
- HD wallet seed should be kept in a Hardware Security Module in production

---

## 🛠️ Production Checklist

- [ ] Set a strong `HD_WALLET_MNEMONIC` and back it up offline
- [ ] Use a managed PostgreSQL instance (RDS, Cloud SQL, etc.)
- [ ] Set `BTC_CONFIRMATIONS=3`, `LTC_CONFIRMATIONS=6` for mainnet security
- [ ] Implement `BTCWallet.send()` / `SOLWallet.send()` with proper TX signing
- [ ] Set up TLS for your PostgreSQL connection (`sslmode=require`)
- [ ] Enable PostgreSQL connection pooling (PgBouncer)
- [ ] Configure `LOG_CHANNEL_ID` for real-time transaction monitoring
- [ ] Set `GUILD_ID` during development, clear for global production deployment
- [ ] Add Prometheus metrics + Grafana dashboard
- [ ] Set up alerting for payout wallet balance thresholds

---

## 📄 License
MIT — see LICENSE file.
