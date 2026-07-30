-- =============================================================================
-- Casino Bot — PostgreSQL Schema
-- Run once on first startup (CREATE TABLE IF NOT EXISTS is idempotent).
-- =============================================================================

-- ── Extensions ───────────────────────────────────────────────────────────────
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ── Users ────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS users (
    discord_id      BIGINT PRIMARY KEY,
    username        TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_banned       BOOLEAN NOT NULL DEFAULT FALSE,
    ban_reason      TEXT,
    referrer_id     BIGINT REFERENCES users(discord_id) ON DELETE SET NULL,
    referral_code   TEXT UNIQUE NOT NULL DEFAULT encode(gen_random_bytes(6), 'hex'),
    total_wagered   NUMERIC(30, 8) NOT NULL DEFAULT 0,
    total_won       NUMERIC(30, 8) NOT NULL DEFAULT 0,
    total_lost      NUMERIC(30, 8) NOT NULL DEFAULT 0,
    total_deposited NUMERIC(30, 8) NOT NULL DEFAULT 0,
    total_withdrawn NUMERIC(30, 8) NOT NULL DEFAULT 0
);

-- ── Balances (one row per user per currency) ──────────────────────────────────
CREATE TABLE IF NOT EXISTS balances (
    discord_id  BIGINT  NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    currency    TEXT    NOT NULL,
    amount      NUMERIC(30, 8) NOT NULL DEFAULT 0 CHECK (amount >= 0),
    PRIMARY KEY (discord_id, currency)
);

-- ── Deposit addresses ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS deposit_addresses (
    id              SERIAL PRIMARY KEY,
    discord_id      BIGINT NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    currency        TEXT NOT NULL,
    address         TEXT NOT NULL UNIQUE,
    derivation_path TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMPTZ,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_deposit_addresses_user ON deposit_addresses(discord_id, currency);
CREATE INDEX IF NOT EXISTS idx_deposit_addresses_addr ON deposit_addresses(address);

-- ── Deposits ──────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS deposits (
    id              SERIAL PRIMARY KEY,
    discord_id      BIGINT NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    currency        TEXT NOT NULL,
    amount          NUMERIC(30, 8) NOT NULL,
    txid            TEXT NOT NULL UNIQUE,
    confirmations   INT NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'pending'  -- pending | confirmed | credited | failed
                    CHECK (status IN ('pending','confirmed','credited','failed')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    credited_at     TIMESTAMPTZ,
    address         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deposits_user ON deposits(discord_id);
CREATE INDEX IF NOT EXISTS idx_deposits_txid ON deposits(txid);

-- ── Withdrawals ───────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS withdrawals (
    id              SERIAL PRIMARY KEY,
    discord_id      BIGINT NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    currency        TEXT NOT NULL,
    amount          NUMERIC(30, 8) NOT NULL,
    fee             NUMERIC(30, 8) NOT NULL DEFAULT 0,
    to_address      TEXT NOT NULL,
    txid            TEXT,
    status          TEXT NOT NULL DEFAULT 'pending'  -- pending | approved | sent | failed | cancelled
                    CHECK (status IN ('pending','approved','sent','failed','cancelled')),
    requested_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at    TIMESTAMPTZ,
    admin_id        BIGINT,
    notes           TEXT
);
CREATE INDEX IF NOT EXISTS idx_withdrawals_user ON withdrawals(discord_id);
CREATE INDEX IF NOT EXISTS idx_withdrawals_status ON withdrawals(status);

-- ── Bets / game history ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS bets (
    id              BIGSERIAL PRIMARY KEY,
    discord_id      BIGINT NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    game            TEXT NOT NULL,       -- dice | coinflip | blackjack | roulette
    currency        TEXT NOT NULL,
    bet_amount      NUMERIC(30, 8) NOT NULL,
    payout_amount   NUMERIC(30, 8) NOT NULL DEFAULT 0,
    profit          NUMERIC(30, 8) NOT NULL,    -- negative = loss
    result          TEXT NOT NULL,      -- win | loss | push
    details         JSONB,              -- game-specific outcome data
    server_seed     TEXT NOT NULL,
    client_seed     TEXT NOT NULL,
    nonce           BIGINT NOT NULL,
    hash            TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bets_user ON bets(discord_id);
CREATE INDEX IF NOT EXISTS idx_bets_game ON bets(game);
CREATE INDEX IF NOT EXISTS idx_bets_created ON bets(created_at DESC);

-- ── House wallets ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS house_wallets (
    id          SERIAL PRIMARY KEY,
    wallet_type TEXT NOT NULL,  -- profit | reserve | payout | loss
    currency    TEXT NOT NULL,
    address     TEXT,
    balance     NUMERIC(30, 8) NOT NULL DEFAULT 0,
    UNIQUE (wallet_type, currency)
);

-- ── House ledger (every internal transfer) ───────────────────────────────────
CREATE TABLE IF NOT EXISTS house_ledger (
    id              BIGSERIAL PRIMARY KEY,
    event_type      TEXT NOT NULL,  -- bet_loss | bet_win | deposit | withdrawal | referral
    currency        TEXT NOT NULL,
    amount          NUMERIC(30, 8) NOT NULL,
    from_wallet     TEXT,           -- 'user:<id>' | 'house:profit' etc.
    to_wallet       TEXT,
    reference_id    BIGINT,         -- bet id / withdrawal id / deposit id
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    notes           TEXT
);
CREATE INDEX IF NOT EXISTS idx_house_ledger_type ON house_ledger(event_type);
CREATE INDEX IF NOT EXISTS idx_house_ledger_created ON house_ledger(created_at DESC);

-- ── Provably fair seeds ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS fair_seeds (
    id              SERIAL PRIMARY KEY,
    discord_id      BIGINT NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    server_seed     TEXT NOT NULL,
    server_seed_hash TEXT NOT NULL,
    client_seed     TEXT NOT NULL DEFAULT encode(gen_random_bytes(16), 'hex'),
    nonce           BIGINT NOT NULL DEFAULT 0,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    rotated_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_fair_seeds_user ON fair_seeds(discord_id, is_active);

-- ── Referrals ──────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS referrals (
    id              SERIAL PRIMARY KEY,
    referrer_id     BIGINT NOT NULL REFERENCES users(discord_id) ON DELETE CASCADE,
    referred_id     BIGINT NOT NULL UNIQUE REFERENCES users(discord_id) ON DELETE CASCADE,
    currency        TEXT NOT NULL,
    bonus_amount    NUMERIC(30, 8) NOT NULL DEFAULT 0,
    paid_out        BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id);

-- ── Audit log ──────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    actor_id    BIGINT,                 -- discord_id or NULL for system
    action      TEXT NOT NULL,
    target_id   BIGINT,
    details     JSONB,
    ip_hash     TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_log(actor_id);

-- ── Config key-value store (admin-editable at runtime) ───────────────────────
CREATE TABLE IF NOT EXISTS bot_config (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_by  BIGINT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Default house wallet rows (inserted only if absent) ────────────────────────
INSERT INTO house_wallets (wallet_type, currency, balance)
SELECT w.wallet_type, c.currency, 0
FROM (VALUES ('profit'), ('reserve'), ('payout'), ('loss')) AS w(wallet_type)
CROSS JOIN (VALUES ('BTC'), ('LTC'), ('SOL')) AS c(currency)
ON CONFLICT DO NOTHING;
