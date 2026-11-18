-- ============================================================================
-- XBOX ACCOUNT MANAGER - DATABASE SCHEMA INITIALIZATION SCRIPT (DDL)
-- Database Engine: SQLite 3
-- Target Mode: WAL (Write-Ahead Logging)
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- 1. BẢNG: accounts
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier              TEXT NOT NULL COLLATE NOCASE,
    display_name            TEXT NULL,
    country                 TEXT NULL CHECK (country IS NULL OR length(country) <= 10),
    note                    TEXT NULL,
    tags                    TEXT NULL,
    auth_state              TEXT NOT NULL DEFAULT 'NOT_AUTHENTICATED',
    encrypted_secret_blob   BLOB NULL,
    encrypted_password_blob BLOB NULL,
    balance_amount          REAL NULL,
    initial_balance         REAL NULL,
    reconciliation_status   TEXT NOT NULL DEFAULT 'PENDING',
    reconciliation_resolution_reason TEXT NULL CHECK (
        reconciliation_resolution_reason IS NULL OR reconciliation_resolution_reason IN (
            'SELLER_FRAUD', 'INTERNAL_LEAK', 'OTHER'
        )
    ),
    reconciliation_resolved_by TEXT NULL,
    reconciliation_resolved_at TEXT NULL,
    reconciliation_note     TEXT NULL,
    imported_at             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    received_at             TEXT NULL,
    balance_currency        TEXT NULL,
    balance_updated_at      TEXT NULL,
    balance_source          TEXT NULL,
    last_sync_status        TEXT NOT NULL DEFAULT 'IDLE',
    last_error_code         TEXT NULL,
    last_error_message      TEXT NULL,
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT uq_accounts_identifier UNIQUE (identifier),
    CONSTRAINT chk_accounts_auth_state CHECK (
        auth_state IN ('NOT_AUTHENTICATED', 'AUTHENTICATED', 'NEEDS_REAUTH')
    ),
    CONSTRAINT chk_accounts_currency_code CHECK (
        balance_currency IS NULL OR length(balance_currency) = 3
    ),
    CONSTRAINT chk_accounts_balance_source CHECK (
        balance_source IS NULL OR balance_source IN ('REVERSE_MS_LOGIN_INTERNAL_API')
    ),
    CONSTRAINT chk_accounts_reconciliation_status CHECK (
        reconciliation_status IN (
            'PENDING', 'VERIFIED_MATCH', 'DISPUTED_DIFF', 'INTERNAL_LEAK', 'RESOLVED'
        )
    ),
    CONSTRAINT chk_accounts_sync_status CHECK (
        last_sync_status IN ('IDLE', 'SYNCING', 'SUCCESS', 'FAILED', 'CANCELLED')
    )
);

CREATE TRIGGER IF NOT EXISTS trg_accounts_updated_at
AFTER UPDATE ON accounts
FOR EACH ROW
BEGIN
    UPDATE accounts
    SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    WHERE id = OLD.id;
END;

-- ----------------------------------------------------------------------------
-- 2. BẢNG: sync_batches
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_batches (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_type            TEXT NOT NULL,
    started_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at             TEXT NULL,
    total_accounts          INTEGER NOT NULL DEFAULT 0,
    success_count           INTEGER NOT NULL DEFAULT 0,
    failed_count            INTEGER NOT NULL DEFAULT 0,
    cancelled_count         INTEGER NOT NULL DEFAULT 0,
    duration_ms             INTEGER NULL,
    status                  TEXT NOT NULL DEFAULT 'RUNNING',
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT chk_batches_trigger_type CHECK (
        trigger_type IN ('MANUAL_ALL', 'MANUAL_SELECTED', 'MANUAL_SINGLE', 'RETRY_FAILED')
    ),
    CONSTRAINT chk_batches_status CHECK (
        status IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED', 'PARTIAL_SUCCESS')
    ),
    CONSTRAINT chk_batches_counts CHECK (
        total_accounts >= 0 AND success_count >= 0 AND failed_count >= 0 AND cancelled_count >= 0
    )
);

-- ----------------------------------------------------------------------------
-- 3. BẢNG: sync_account_errors
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_account_errors (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id                INTEGER NOT NULL,
    account_id              INTEGER NOT NULL,
    error_code              TEXT NOT NULL,
    error_message           TEXT NOT NULL,
    raw_response_snippet    TEXT NULL,
    occurred_at             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT fk_errors_batch_id FOREIGN KEY (batch_id)
        REFERENCES sync_batches(id) ON DELETE CASCADE,
    CONSTRAINT fk_errors_account_id FOREIGN KEY (account_id)
        REFERENCES accounts(id) ON DELETE CASCADE
);

-- ----------------------------------------------------------------------------
-- 4. BẢNG: order_history
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS order_history (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id              INTEGER NOT NULL,
    order_id                TEXT NOT NULL,
    ordered_date            TEXT NOT NULL,
    description             TEXT NOT NULL,
    amount                  REAL NOT NULL,
    currency                TEXT NOT NULL,
    order_state             TEXT NOT NULL,
    transaction_status      INTEGER NOT NULL DEFAULT 0,
    piid                    TEXT NULL,
    user_id                 TEXT NULL,
    email                   TEXT NULL,
    country                 TEXT NULL,
    line_items_json         TEXT NULL,
    synced_at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT uq_order_history_account_order UNIQUE (account_id, order_id),
    CONSTRAINT fk_order_history_account_id FOREIGN KEY (account_id)
        REFERENCES accounts(id) ON DELETE CASCADE
);

-- ----------------------------------------------------------------------------
-- 5. HỆ THỐNG CHỈ MỤC TỐI ƯU HÓA HIỆU NĂNG (INDEXES)
-- ----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_accounts_auth_state
ON accounts(auth_state);

CREATE INDEX IF NOT EXISTS idx_accounts_last_sync_status
ON accounts(last_sync_status);

CREATE INDEX IF NOT EXISTS idx_accounts_balance_updated_at
ON accounts(balance_updated_at);

CREATE INDEX IF NOT EXISTS idx_accounts_country
ON accounts(country) WHERE country IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_accounts_balance_amount
ON accounts(balance_amount);

CREATE INDEX IF NOT EXISTS idx_accounts_reconciliation_status
ON accounts(reconciliation_status);

CREATE INDEX IF NOT EXISTS idx_accounts_reconciliation_priority_id_asc
ON accounts((CASE reconciliation_status WHEN 'DISPUTED_DIFF' THEN 0 WHEN 'INTERNAL_LEAK' THEN 0 WHEN 'PENDING' THEN 1 WHEN 'VERIFIED_MATCH' THEN 2 WHEN 'RESOLVED' THEN 3 ELSE 4 END), id ASC);

CREATE INDEX IF NOT EXISTS idx_accounts_reconciliation_priority_id_desc
ON accounts((CASE reconciliation_status WHEN 'DISPUTED_DIFF' THEN 0 WHEN 'INTERNAL_LEAK' THEN 0 WHEN 'PENDING' THEN 1 WHEN 'VERIFIED_MATCH' THEN 2 WHEN 'RESOLVED' THEN 3 ELSE 4 END), id DESC);

CREATE INDEX IF NOT EXISTS idx_accounts_tags
ON accounts(tags) WHERE tags IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_sync_batches_started_at
ON sync_batches(started_at DESC);

CREATE INDEX IF NOT EXISTS idx_sync_account_errors_batch_account
ON sync_account_errors(batch_id, account_id);

CREATE INDEX IF NOT EXISTS idx_sync_account_errors_code
ON sync_account_errors(error_code);

CREATE INDEX IF NOT EXISTS idx_order_history_account_id
ON order_history(account_id);

CREATE INDEX IF NOT EXISTS idx_order_history_ordered_date
ON order_history(ordered_date DESC);
-- ----------------------------------------------------------------------------
-- 6. BẢNG: mail_server_configs
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS mail_server_configs (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    domain                  TEXT NOT NULL COLLATE NOCASE UNIQUE,
    mail_host               TEXT NOT NULL,
    port                    INTEGER NOT NULL DEFAULT 993 CHECK (port BETWEEN 1 AND 65535),
    use_ssl                 INTEGER NOT NULL DEFAULT 1 CHECK (use_ssl = 1),
    enabled                 INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- ----------------------------------------------------------------------------
-- 7. BẢNG: account_mail_credentials
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS account_mail_credentials (
    account_id                  INTEGER PRIMARY KEY,
    mailbox_address             TEXT NOT NULL COLLATE NOCASE,
    encrypted_mail_password_blob BLOB NOT NULL,
    updated_at                  TEXT NOT NULL DEFAULT (
        strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    ),

    CONSTRAINT fk_mail_credentials_account_id FOREIGN KEY (account_id)
        REFERENCES accounts(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_mail_server_configs_domain
ON mail_server_configs(domain);

CREATE INDEX IF NOT EXISTS idx_account_mail_credentials_mailbox
ON account_mail_credentials(mailbox_address);
