"""SQLite implementation of AccountRepositoryProtocol."""

import json
import sqlite3
from datetime import UTC, datetime

from xbox_manager.core.dto import (
    AccountBalanceUpdateDTO,
    AccountFilterDTO,
    AccountListItemDTO,
    OrderLineItemDTO,
    OrderTransactionDTO,
)
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    PersistenceError,
    RecordNotFoundError,
)
from xbox_manager.core.value_objects import (
    AccountSortField,
    AuthState,
    BalanceSource,
    BatchStatus,
    OrderState,
    ReconciliationResolutionReason,
    ReconciliationStatus,
    SyncStatus,
    TransactionProductType,
    TriggerType,
)
from xbox_manager.infrastructure.db.connection import transaction


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _serialize_line_items(line_items: tuple[OrderLineItemDTO, ...]) -> str:
    data = [
        {
            "line_item_id": item.line_item_id,
            "product_id": item.product_id,
            "sku_id": item.sku_id,
            "product_type": item.product_type,
            "description": item.description,
            "quantity": item.quantity,
            "total_amount": item.total_amount,
            "tax": item.tax,
            "classified_type": str(item.classified_type.value),
            "robux_amount": item.robux_amount,
        }
        for item in line_items
    ]
    return json.dumps(data, separators=(",", ":"))


def _deserialize_line_items(raw_json: str | None) -> tuple[OrderLineItemDTO, ...]:
    if not raw_json:
        return ()
    try:
        items_data = json.loads(raw_json)
        if not isinstance(items_data, list):
            return ()
        items: list[OrderLineItemDTO] = []
        for d in items_data:
            if not isinstance(d, dict):
                continue
            type_val = str(d.get("classified_type", "UNKNOWN")).upper()
            try:
                classified_type = TransactionProductType(type_val)
            except ValueError:
                classified_type = TransactionProductType.UNKNOWN
            items.append(
                OrderLineItemDTO(
                    line_item_id=str(d.get("line_item_id", "")),
                    product_id=str(d.get("product_id", "")),
                    sku_id=str(d.get("sku_id", "")),
                    product_type=str(d.get("product_type", "")),
                    description=str(d.get("description", "")),
                    quantity=int(d.get("quantity", 1)),
                    total_amount=float(d.get("total_amount", 0.0)),
                    tax=float(d.get("tax", 0.0)),
                    classified_type=classified_type,
                    robux_amount=d.get("robux_amount"),
                )
            )
        return tuple(items)
    except (json.JSONDecodeError, ValueError, TypeError):
        return ()


def _format_datetime(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_datetime(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    try:
        clean_str = dt_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (ValueError, TypeError):
        return None


def _row_to_account(row: sqlite3.Row) -> Account:
    return Account(
        id=row["id"],
        identifier=row["identifier"],
        display_name=row["display_name"],
        country=row["country"],
        note=row["note"],
        tags=row["tags"],
        auth_state=AuthState(row["auth_state"]),
        encrypted_secret_blob=row["encrypted_secret_blob"],
        encrypted_password_blob=row["encrypted_password_blob"],
        balance_amount=float(row["balance_amount"]) if row["balance_amount"] is not None else None,
        initial_balance=(
            float(row["initial_balance"]) if row["initial_balance"] is not None else None
        ),
        reconciliation_status=ReconciliationStatus(row["reconciliation_status"]),
        reconciliation_resolution_reason=(
            ReconciliationResolutionReason(row["reconciliation_resolution_reason"])
            if row["reconciliation_resolution_reason"] is not None
            else None
        ),
        reconciliation_resolved_by=row["reconciliation_resolved_by"],
        reconciliation_resolved_at=_parse_datetime(row["reconciliation_resolved_at"]),
        reconciliation_note=row["reconciliation_note"],
        imported_at=_parse_datetime(row["imported_at"]) or datetime.now(UTC),
        received_at=_parse_datetime(row["received_at"]),
        balance_currency=row["balance_currency"],
        balance_updated_at=_parse_datetime(row["balance_updated_at"]),
        balance_source=BalanceSource(row["balance_source"]) if row["balance_source"] else None,
        last_sync_status=SyncStatus(row["last_sync_status"]),
        last_error_code=row["last_error_code"],
        last_error_message=row["last_error_message"],
        created_at=_parse_datetime(row["created_at"]) or datetime.now(UTC),
        updated_at=_parse_datetime(row["updated_at"]) or datetime.now(UTC),
    )


def _filter_conditions(
    filter_dto: AccountFilterDTO,
) -> tuple[list[str], list[str | int | float | None]]:
    conditions: list[str] = []
    params: list[str | int | float | None] = []
    if filter_dto.search_query and filter_dto.search_query.strip():
        pattern = f"%{_escape_like(filter_dto.search_query.strip())}%"
        conditions.append(
            "(identifier LIKE ? ESCAPE '\\' OR display_name LIKE ? ESCAPE '\\' "
            "OR note LIKE ? ESCAPE '\\')"
        )
        params.extend((pattern, pattern, pattern))
    if filter_dto.sync_status is not None:
        conditions.append("last_sync_status = ?")
        params.append(filter_dto.sync_status.value)
    if filter_dto.auth_state is not None:
        conditions.append("auth_state = ?")
        params.append(filter_dto.auth_state.value)
    if filter_dto.country and filter_dto.country.strip():
        conditions.append("country = ? COLLATE NOCASE")
        params.append(filter_dto.country.strip())
    if filter_dto.display_name and filter_dto.display_name.strip():
        conditions.append("display_name LIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(filter_dto.display_name.strip())}%")
    if filter_dto.tag and filter_dto.tag.strip():
        tag = filter_dto.tag.strip()
        conditions.append("(tags LIKE ? ESCAPE '\\' OR tags = ?)")
        params.extend((f"%{_escape_like(tag)}%", tag))
    if filter_dto.has_balance is not None:
        conditions.append(
            "balance_amount IS NOT NULL" if filter_dto.has_balance else "balance_amount IS NULL"
        )
    if filter_dto.balance_updated_before is not None:
        conditions.append("balance_updated_at < ?")
        params.append(_format_datetime(filter_dto.balance_updated_before))
    if filter_dto.balance_updated_after is not None:
        conditions.append("balance_updated_at > ?")
        params.append(_format_datetime(filter_dto.balance_updated_after))
    return conditions, params


def _row_to_sync_batch(row: sqlite3.Row) -> SyncBatch:
    return SyncBatch(
        id=row["id"],
        trigger_type=TriggerType(row["trigger_type"]),
        started_at=_parse_datetime(row["started_at"]) or datetime.now(UTC),
        finished_at=_parse_datetime(row["finished_at"]),
        total_accounts=row["total_accounts"],
        success_count=row["success_count"],
        failed_count=row["failed_count"],
        cancelled_count=row["cancelled_count"],
        duration_ms=row["duration_ms"],
        status=BatchStatus(row["status"]),
        created_at=_parse_datetime(row["created_at"]) or datetime.now(UTC),
    )


def _row_to_sync_error(row: sqlite3.Row) -> SyncAccountError:
    return SyncAccountError(
        id=row["id"],
        batch_id=row["batch_id"],
        account_id=row["account_id"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        raw_response_snippet=row["raw_response_snippet"],
        occurred_at=_parse_datetime(row["occurred_at"]) or datetime.now(UTC),
    )


class SqliteAccountRepository:
    """Repository managing Account, SyncBatch, and SyncAccountError persistence in SQLite."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    def count_accounts(self) -> int:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT COUNT(*) FROM accounts;")
            return int(cursor.fetchone()[0])
        finally:
            cursor.close()

    def list_identifiers(self) -> list[str]:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT identifier FROM accounts ORDER BY identifier COLLATE NOCASE;")
            return [str(row[0]) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def list_distinct_countries(self) -> list[tuple[str, int]]:
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT country, COUNT(*) as count FROM accounts "
                "WHERE country IS NOT NULL GROUP BY country ORDER BY count DESC, country ASC;"
            )
            return [(str(row["country"]), int(row["count"])) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def count_and_filter(self, filter_dto: AccountFilterDTO) -> int:
        conditions, params = _filter_conditions(filter_dto)
        query = "SELECT COUNT(*) FROM accounts"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        cursor = self._conn.cursor()
        try:
            cursor.execute(query + ";", params)
            return int(cursor.fetchone()[0])
        finally:
            cursor.close()

    def search_and_filter_rows(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 100,
        sort_field: AccountSortField = AccountSortField.ID,
        sort_desc: bool = False,
    ) -> list[AccountListItemDTO]:
        columns = {
            AccountSortField.ID: "accounts.id",
            AccountSortField.IDENTIFIER: "accounts.identifier",
            AccountSortField.DISPLAY_NAME: "accounts.display_name",
            AccountSortField.COUNTRY: "accounts.country",
            AccountSortField.BALANCE_AMOUNT: "accounts.balance_amount",
            AccountSortField.INITIAL_BALANCE: "accounts.initial_balance",
            AccountSortField.BALANCE_UPDATED_AT: "accounts.balance_updated_at",
            AccountSortField.LAST_SYNC_STATUS: "accounts.last_sync_status",
            AccountSortField.RECONCILIATION_STATUS: "accounts.reconciliation_status",
            AccountSortField.CREATED_AT: "accounts.created_at",
            AccountSortField.UPDATED_AT: "accounts.updated_at",
        }
        conditions, params = _filter_conditions(filter_dto)
        query = (
            "SELECT accounts.id, accounts.identifier, accounts.display_name, accounts.country, "
            "accounts.tags, accounts.auth_state, accounts.balance_amount, "
            "accounts.balance_currency, accounts.balance_updated_at, accounts.last_sync_status, "
            "accounts.initial_balance, accounts.reconciliation_status, "
            "accounts.reconciliation_resolution_reason, accounts.reconciliation_resolved_by, "
            "accounts.reconciliation_resolved_at, accounts.reconciliation_note, "
            "accounts.last_error_code, accounts.last_error_message, accounts.created_at, "
            "accounts.updated_at, accounts.received_at, m.mailbox_address, "
            "accounts.encrypted_password_blob IS NOT NULL AS has_password, "
            "accounts.encrypted_secret_blob IS NOT NULL AS has_token FROM accounts "
            "LEFT JOIN account_mail_credentials AS m ON m.account_id = accounts.id"
        )
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        direction = "DESC" if sort_desc else "ASC"
        priority_order = (
            "CASE accounts.reconciliation_status "
            "WHEN 'DISPUTED_DIFF' THEN 0 "
            "WHEN 'INTERNAL_LEAK' THEN 0 "
            "WHEN 'PENDING' THEN 1 "
            "WHEN 'VERIFIED_MATCH' THEN 2 "
            "WHEN 'RESOLVED' THEN 3 "
            "ELSE 4 END ASC, "
        )
        if sort_field == AccountSortField.BALANCE_AMOUNT:
            order_by = f"accounts.balance_amount IS NULL ASC, accounts.balance_amount {direction}"
        elif sort_field == AccountSortField.RECONCILIATION_STATUS:
            order_by = (
                "CASE accounts.reconciliation_status "
                "WHEN 'DISPUTED_DIFF' THEN 0 "
                "WHEN 'INTERNAL_LEAK' THEN 0 "
                "WHEN 'PENDING' THEN 1 "
                "WHEN 'VERIFIED_MATCH' THEN 2 "
                "WHEN 'RESOLVED' THEN 3 "
                "ELSE 4 END "
                f"{direction}, "
                f"{columns[sort_field]} {direction}"
            )
        else:
            order_by = f"{columns[sort_field]} {direction}"
        query += f" ORDER BY {priority_order}{order_by} LIMIT ? OFFSET ?;"
        params.extend((max(limit, 0), max(offset, 0)))
        cursor = self._conn.cursor()
        try:
            cursor.execute(query, params)
            return [
                AccountListItemDTO(
                    id=row["id"],
                    identifier=row["identifier"],
                    display_name=row["display_name"],
                    tags=row["tags"],
                    auth_state=AuthState(row["auth_state"]),
                    balance_amount=float(row["balance_amount"])
                    if row["balance_amount"] is not None
                    else None,
                    balance_currency=row["balance_currency"],
                    balance_updated_at=_parse_datetime(row["balance_updated_at"]),
                    last_sync_status=SyncStatus(row["last_sync_status"]),
                    last_error_code=row["last_error_code"],
                    last_error_message=row["last_error_message"],
                    created_at=_parse_datetime(row["created_at"]) or datetime.now(UTC),
                    updated_at=_parse_datetime(row["updated_at"]) or datetime.now(UTC),
                    has_password=bool(row["has_password"]),
                    has_token=bool(row["has_token"]),
                    country=row["country"],
                    initial_balance=(
                        float(row["initial_balance"])
                        if row["initial_balance"] is not None
                        else None
                    ),
                    reconciliation_status=ReconciliationStatus(row["reconciliation_status"]),
                    reconciliation_resolution_reason=(
                        ReconciliationResolutionReason(row["reconciliation_resolution_reason"])
                        if row["reconciliation_resolution_reason"] is not None
                        else None
                    ),
                    reconciliation_resolved_by=row["reconciliation_resolved_by"],
                    reconciliation_resolved_at=_parse_datetime(row["reconciliation_resolved_at"]),
                    reconciliation_note=row["reconciliation_note"],
                    mailbox_address=row["mailbox_address"],
                    received_at=_parse_datetime(row["received_at"]),
                )
                for row in cursor.fetchall()
            ]
        finally:
            cursor.close()

    def update_profile(
        self, account_id: int, display_name: str | None, note: str | None, tags: str | None
    ) -> bool:
        with transaction(self._conn) as cursor:
            cursor.execute(
                "UPDATE accounts SET display_name = ?, note = ?, tags = ? WHERE id = ?;",
                (display_name, note, tags, account_id),
            )
            return cursor.rowcount > 0

    def update_auth_credentials(
        self, account_id: int, encrypted_secret_blob: bytes | None, auth_state: AuthState
    ) -> None:
        with transaction(self._conn) as cursor:
            cursor.execute(
                "UPDATE accounts SET encrypted_secret_blob = ?, auth_state = ? WHERE id = ?;",
                (encrypted_secret_blob, auth_state.value, account_id),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Account with id {account_id} not found.")

    def clear_auth_credentials(self, account_id: int) -> None:
        self.update_auth_credentials(account_id, None, AuthState.NOT_AUTHENTICATED)

    def clear_password_blob(self, account_id: int) -> bool:
        with transaction(self._conn) as cursor:
            cursor.execute(
                "UPDATE accounts SET encrypted_password_blob = NULL WHERE id = ?;", (account_id,)
            )
            return cursor.rowcount > 0

    def get_by_id(self, account_id: int) -> Account | None:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT * FROM accounts WHERE id = ?;", (account_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            return _row_to_account(row)
        finally:
            cursor.close()

    def get_by_identifier(self, identifier: str) -> Account | None:
        norm_identifier = identifier.strip().lower()
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM accounts WHERE identifier = ? COLLATE NOCASE;",
                (norm_identifier,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return _row_to_account(row)
        finally:
            cursor.close()

    def list_all(self) -> list[Account]:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT * FROM accounts ORDER BY id ASC;")
            return [_row_to_account(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def exists_by_identifier(self, identifier: str, exclude_id: int | None = None) -> bool:
        query = "SELECT 1 FROM accounts WHERE identifier = ? COLLATE NOCASE"
        params: tuple[str | int, ...] = (identifier.strip().lower(),)
        if exclude_id is not None:
            query += " AND id != ?"
            params += (exclude_id,)
        query += " LIMIT 1;"
        cursor = self._conn.cursor()
        try:
            cursor.execute(query, params)
            return cursor.fetchone() is not None
        finally:
            cursor.close()

    def search_and_filter(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 1000,
    ) -> list[Account]:
        conditions, params = _filter_conditions(filter_dto)
        query = "SELECT * FROM accounts"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY id ASC LIMIT ? OFFSET ?;"
        params.extend((max(limit, 0), max(offset, 0)))
        cursor = self._conn.cursor()
        try:
            cursor.execute(query, params)
            return [_row_to_account(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def create(self, account: Account) -> Account:
        query = """
            INSERT INTO accounts (
                identifier, display_name, country, note, tags, auth_state,
                encrypted_secret_blob, encrypted_password_blob, balance_amount,
                initial_balance, reconciliation_status,
                reconciliation_resolution_reason, reconciliation_resolved_by,
                reconciliation_resolved_at, reconciliation_note, imported_at,
                received_at, balance_currency, balance_updated_at, balance_source,
                last_sync_status, last_error_code, last_error_message, created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        params = (
            account.identifier,
            account.display_name,
            account.country,
            account.note,
            account.tags,
            account.auth_state.value,
            account.encrypted_secret_blob,
            account.encrypted_password_blob,
            account.balance_amount,
            account.initial_balance,
            account.reconciliation_status.value,
            account.reconciliation_resolution_reason.value
            if account.reconciliation_resolution_reason is not None
            else None,
            account.reconciliation_resolved_by,
            _format_datetime(account.reconciliation_resolved_at),
            account.reconciliation_note,
            _format_datetime(account.imported_at),
            _format_datetime(account.received_at),
            account.balance_currency,
            _format_datetime(account.balance_updated_at),
            account.balance_source.value if account.balance_source else None,
            account.last_sync_status.value,
            account.last_error_code,
            account.last_error_message,
            _format_datetime(account.created_at),
            _format_datetime(account.updated_at),
        )

        with transaction(self._conn) as cursor:
            try:
                cursor.execute(query, params)
                inserted_id = cursor.lastrowid
                if inserted_id is None:
                    raise PersistenceError("Insert into accounts did not return rowid.")
                account.id = inserted_id
                return account
            except sqlite3.IntegrityError as exc:
                err_msg = str(exc).lower()
                if "unique" in err_msg or "uq_accounts_identifier" in err_msg:
                    raise AccountDuplicateError(
                        f"Account with identifier '{account.identifier}' already exists.",
                        safe_details=str(exc),
                    ) from exc
                raise PersistenceError(
                    f"Integrity error creating account '{account.identifier}'",
                    safe_details=str(exc),
                ) from exc

    def update(self, account: Account) -> Account:
        if account.id is None:
            raise PersistenceError("Cannot update account without an id.")

        query = """
            UPDATE accounts
            SET display_name = ?,
                country = ?,
                note = ?,
                tags = ?,
                auth_state = ?,
                encrypted_secret_blob = ?,
                encrypted_password_blob = ?,
                balance_amount = ?,
                initial_balance = ?,
                reconciliation_status = ?,
                reconciliation_resolution_reason = ?,
                reconciliation_resolved_by = ?,
                reconciliation_resolved_at = ?,
                reconciliation_note = ?,
                imported_at = ?,
                received_at = ?,
                balance_currency = ?,
                balance_updated_at = ?,
                balance_source = ?,
                last_sync_status = ?,
                last_error_code = ?,
                last_error_message = ?
            WHERE id = ?;
        """
        params = (
            account.display_name,
            account.country,
            account.note,
            account.tags,
            account.auth_state.value,
            account.encrypted_secret_blob,
            account.encrypted_password_blob,
            account.balance_amount,
            account.initial_balance,
            account.reconciliation_status.value,
            account.reconciliation_resolution_reason.value
            if account.reconciliation_resolution_reason is not None
            else None,
            account.reconciliation_resolved_by,
            _format_datetime(account.reconciliation_resolved_at),
            account.reconciliation_note,
            _format_datetime(account.imported_at),
            _format_datetime(account.received_at),
            account.balance_currency,
            _format_datetime(account.balance_updated_at),
            account.balance_source.value if account.balance_source else None,
            account.last_sync_status.value,
            account.last_error_code,
            account.last_error_message,
            account.id,
        )

        with transaction(self._conn) as cursor:
            cursor.execute(query, params)
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Account with id {account.id} not found.")

        refetched = self.get_by_id(account.id)
        if refetched is not None:
            account.updated_at = refetched.updated_at
        return account

    def update_many(self, accounts: list[Account]) -> None:
        if not accounts:
            return
        if any(account.id is None for account in accounts):
            raise PersistenceError("Cannot update accounts without ids.")
        query = """
            UPDATE accounts
            SET display_name = ?,
                country = ?,
                note = ?,
                tags = ?,
                auth_state = ?,
                encrypted_secret_blob = ?,
                encrypted_password_blob = ?,
                balance_amount = ?,
                initial_balance = ?,
                reconciliation_status = ?,
                reconciliation_resolution_reason = ?,
                reconciliation_resolved_by = ?,
                reconciliation_resolved_at = ?,
                reconciliation_note = ?,
                imported_at = ?,
                received_at = ?,
                balance_currency = ?,
                balance_updated_at = ?,
                balance_source = ?,
                last_sync_status = ?,
                last_error_code = ?,
                last_error_message = ?
            WHERE id = ?;
        """
        rows = [
            (
                account.display_name,
                account.country,
                account.note,
                account.tags,
                account.auth_state.value,
                account.encrypted_secret_blob,
                account.encrypted_password_blob,
                account.balance_amount,
                account.initial_balance,
                account.reconciliation_status.value,
                account.reconciliation_resolution_reason.value
                if account.reconciliation_resolution_reason is not None
                else None,
                account.reconciliation_resolved_by,
                _format_datetime(account.reconciliation_resolved_at),
                account.reconciliation_note,
                _format_datetime(account.imported_at),
                _format_datetime(account.received_at),
                account.balance_currency,
                _format_datetime(account.balance_updated_at),
                account.balance_source.value if account.balance_source else None,
                account.last_sync_status.value,
                account.last_error_code,
                account.last_error_message,
                account.id,
            )
            for account in accounts
        ]
        with transaction(self._conn) as cursor:
            cursor.executemany(query, rows)
            if cursor.rowcount != len(rows):
                raise RecordNotFoundError("One or more accounts to update were not found.")

    def create_bulk(self, accounts: list[Account]) -> int:
        """Insert account entities using one transaction and an executemany batch."""
        if not accounts:
            return 0
        query = """
            INSERT INTO accounts (
                identifier, display_name, country, note, tags, auth_state,
                encrypted_secret_blob, encrypted_password_blob, balance_amount,
                initial_balance, reconciliation_status,
                reconciliation_resolution_reason, reconciliation_resolved_by,
                reconciliation_resolved_at, reconciliation_note, imported_at,
                received_at, balance_currency, balance_updated_at, balance_source,
                last_sync_status, last_error_code, last_error_message, created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        rows = [
            (
                account.identifier,
                account.display_name,
                account.country,
                account.note,
                account.tags,
                account.auth_state.value,
                account.encrypted_secret_blob,
                account.encrypted_password_blob,
                account.balance_amount,
                account.initial_balance,
                account.reconciliation_status.value,
                account.reconciliation_resolution_reason.value
                if account.reconciliation_resolution_reason is not None
                else None,
                account.reconciliation_resolved_by,
                _format_datetime(account.reconciliation_resolved_at),
                account.reconciliation_note,
                _format_datetime(account.imported_at),
                _format_datetime(account.received_at),
                account.balance_currency,
                _format_datetime(account.balance_updated_at),
                account.balance_source.value if account.balance_source else None,
                account.last_sync_status.value,
                account.last_error_code,
                account.last_error_message,
                _format_datetime(account.created_at),
                _format_datetime(account.updated_at),
            )
            for account in accounts
        ]
        with transaction(self._conn) as cursor:
            try:
                cursor.executemany(query, rows)
            except sqlite3.IntegrityError as exc:
                if "unique" in str(exc).lower() or "uq_accounts_identifier" in str(exc).lower():
                    raise AccountDuplicateError(
                        "An account identifier already exists.", safe_details=str(exc)
                    ) from exc
                raise
            return cursor.rowcount

    def create_bulk_ignore_duplicates(self, accounts: list[Account]) -> tuple[int, int]:
        if not accounts:
            return 0, 0
        query = """
            INSERT OR IGNORE INTO accounts (
                identifier, display_name, country, note, tags, auth_state,
                encrypted_secret_blob, encrypted_password_blob, balance_amount,
                initial_balance, reconciliation_status,
                reconciliation_resolution_reason, reconciliation_resolved_by,
                reconciliation_resolved_at, reconciliation_note, imported_at,
                received_at, balance_currency, balance_updated_at, balance_source,
                last_sync_status, last_error_code, last_error_message, created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        rows = [
            (
                account.identifier,
                account.display_name,
                account.country,
                account.note,
                account.tags,
                account.auth_state.value,
                account.encrypted_secret_blob,
                account.encrypted_password_blob,
                account.balance_amount,
                account.initial_balance,
                account.reconciliation_status.value,
                account.reconciliation_resolution_reason.value
                if account.reconciliation_resolution_reason is not None
                else None,
                account.reconciliation_resolved_by,
                _format_datetime(account.reconciliation_resolved_at),
                account.reconciliation_note,
                _format_datetime(account.imported_at),
                _format_datetime(account.received_at),
                account.balance_currency,
                _format_datetime(account.balance_updated_at),
                account.balance_source.value if account.balance_source else None,
                account.last_sync_status.value,
                account.last_error_code,
                account.last_error_message,
                _format_datetime(account.created_at),
                _format_datetime(account.updated_at),
            )
            for account in accounts
        ]
        with transaction(self._conn) as cursor:
            cursor.executemany(query, rows)
            inserted = cursor.rowcount
            return inserted, len(accounts) - inserted

    def update_password_blob(self, account_id: int, encrypted_password_blob: bytes | None) -> None:
        """Persist a password ciphertext without changing other account fields."""
        with transaction(self._conn) as cursor:
            cursor.execute(
                "UPDATE accounts SET encrypted_password_blob = ? WHERE id = ?;",
                (encrypted_password_blob, account_id),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Account with id {account_id} not found.")

    def resolve_reconciliation(
        self,
        account_id: int,
        reconciliation_status: str,
        reason: str | None,
        resolved_by: str | None,
        resolved_at: datetime | None,
        note: str | None,
    ) -> Account | None:
        """Persist manual resolution metadata for an account that has already been adjudicated."""
        account = self.get_by_id(account_id)
        if account is None:
            return None
        account.reconciliation_status = ReconciliationStatus(reconciliation_status)
        account.reconciliation_resolution_reason = (
            ReconciliationResolutionReason(reason) if reason is not None else None
        )
        account.reconciliation_resolved_by = resolved_by.strip() if resolved_by else None
        account.reconciliation_resolved_at = resolved_at
        account.reconciliation_note = note.strip() if note is not None else None
        return self.update(account)

    def delete(self, account_id: int) -> bool:
        with transaction(self._conn) as cursor:
            cursor.execute("DELETE FROM accounts WHERE id = ?;", (account_id,))
            return cursor.rowcount > 0

    def delete_by_identifier(self, identifier: str) -> bool:
        norm_identifier = identifier.strip().lower()
        with transaction(self._conn) as cursor:
            cursor.execute(
                "DELETE FROM accounts WHERE identifier = ? COLLATE NOCASE;",
                (norm_identifier,),
            )
            return cursor.rowcount > 0

    def delete_bulk(self, account_ids: list[int]) -> int:
        if not account_ids:
            return 0
        placeholders = ",".join("?" for _ in account_ids)
        with transaction(self._conn) as cursor:
            cursor.execute(f"DELETE FROM accounts WHERE id IN ({placeholders});", account_ids)
            return cursor.rowcount

    def update_balance_and_status(
        self,
        account_id: int,
        amount: float | None,
        currency: str | None,
        updated_at: datetime | None,
        source: BalanceSource | None,
        status: SyncStatus,
        country: str | None = None,
        display_name: str | None = None,
    ) -> None:
        query = """
            UPDATE accounts
            SET balance_amount = ?,
                balance_currency = ?,
                balance_updated_at = ?,
                balance_source = ?,
                last_sync_status = ?,
                last_error_code = CASE WHEN ? = 'SUCCESS' THEN NULL ELSE last_error_code END,
                last_error_message = CASE WHEN ? = 'SUCCESS' THEN NULL ELSE last_error_message END,
                country = COALESCE(?, country),
                display_name = COALESCE(?, display_name)
            WHERE id = ?;
        """
        params = (
            amount,
            currency.upper() if currency else None,
            _format_datetime(updated_at),
            source.value if source else None,
            status.value,
            status.value,
            status.value,
            country.strip().upper() if country and len(country.strip()) == 2 else country,
            display_name,
            account_id,
        )
        with transaction(self._conn) as cursor:
            cursor.execute(query, params)
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Account with id {account_id} not found.")

    def batch_update_balances(self, updates: list[AccountBalanceUpdateDTO]) -> None:
        if not updates:
            return

        query = """
            UPDATE accounts
            SET balance_amount = ?,
                balance_currency = ?,
                balance_updated_at = ?,
                balance_source = ?,
                last_sync_status = ?,
                last_error_code = ?,
                last_error_message = ?,
                country = COALESCE(?, country),
                display_name = COALESCE(?, display_name)
            WHERE id = ?;
        """
        rows = [
            (
                u.balance_amount,
                u.balance_currency.upper() if u.balance_currency else None,
                _format_datetime(u.balance_updated_at),
                u.balance_source.value if u.balance_source else None,
                u.last_sync_status.value,
                u.last_error_code,
                u.last_error_message,
                u.country.strip().upper()
                if u.country and len(u.country.strip()) == 2
                else u.country,
                u.display_name,
                u.account_id,
            )
            for u in updates
        ]

        with transaction(self._conn) as cursor:
            cursor.executemany(query, rows)

    def create_sync_batch(self, batch: SyncBatch) -> SyncBatch:
        query = """
            INSERT INTO sync_batches (
                trigger_type, started_at, finished_at, total_accounts,
                success_count, failed_count, cancelled_count, duration_ms,
                status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        params = (
            batch.trigger_type.value,
            _format_datetime(batch.started_at),
            _format_datetime(batch.finished_at),
            batch.total_accounts,
            batch.success_count,
            batch.failed_count,
            batch.cancelled_count,
            batch.duration_ms,
            batch.status.value,
            _format_datetime(batch.created_at),
        )
        with transaction(self._conn) as cursor:
            cursor.execute(query, params)
            inserted_id = cursor.lastrowid
            if inserted_id is None:
                raise PersistenceError("Insert into sync_batches did not return rowid.")
            batch.id = inserted_id
            return batch

    def update_sync_batch(self, batch: SyncBatch) -> None:
        if batch.id is None:
            raise PersistenceError("Cannot update sync batch without an id.")

        query = """
            UPDATE sync_batches
            SET finished_at = ?,
                total_accounts = ?,
                success_count = ?,
                failed_count = ?,
                cancelled_count = ?,
                duration_ms = ?,
                status = ?
            WHERE id = ?;
        """
        params = (
            _format_datetime(batch.finished_at),
            batch.total_accounts,
            batch.success_count,
            batch.failed_count,
            batch.cancelled_count,
            batch.duration_ms,
            batch.status.value,
            batch.id,
        )
        with transaction(self._conn) as cursor:
            cursor.execute(query, params)
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Sync batch with id {batch.id} not found.")

    def get_sync_batch(self, batch_id: int) -> SyncBatch | None:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT * FROM sync_batches WHERE id = ?;", (batch_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            return _row_to_sync_batch(row)
        finally:
            cursor.close()

    def list_sync_batches(self, limit: int = 50) -> list[SyncBatch]:
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM sync_batches ORDER BY started_at DESC LIMIT ?;",
                (limit,),
            )
            return [_row_to_sync_batch(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def record_sync_error(self, error: SyncAccountError) -> None:
        query = """
            INSERT INTO sync_account_errors (
                batch_id, account_id, error_code, error_message,
                raw_response_snippet, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?);
        """
        params = (
            error.batch_id,
            error.account_id,
            error.error_code,
            error.error_message,
            error.raw_response_snippet,
            _format_datetime(error.occurred_at),
        )
        with transaction(self._conn) as cursor:
            cursor.execute(query, params)
            inserted_id = cursor.lastrowid
            if inserted_id is None:
                raise PersistenceError("Insert into sync_account_errors did not return rowid.")
            error.id = inserted_id

    def record_sync_errors_bulk(self, errors: list[SyncAccountError]) -> None:
        if not errors:
            return

        query = """
            INSERT INTO sync_account_errors (
                batch_id, account_id, error_code, error_message,
                raw_response_snippet, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?);
        """
        rows = [
            (
                e.batch_id,
                e.account_id,
                e.error_code,
                e.error_message,
                e.raw_response_snippet,
                _format_datetime(e.occurred_at),
            )
            for e in errors
        ]
        with transaction(self._conn) as cursor:
            cursor.executemany(query, rows)

    def get_recent_errors(self, batch_id: int) -> list[SyncAccountError]:
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM sync_account_errors WHERE batch_id = ? ORDER BY id ASC;",
                (batch_id,),
            )
            return [_row_to_sync_error(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def prune_old_batches(self, days: int = 60) -> int:
        """Delete sync batches older than specified days and cascade errors.

        DatabaseSchema §10.4.
        """
        query = """
            DELETE FROM sync_batches
            WHERE started_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-' || ? || ' days');
        """
        with transaction(self._conn) as cursor:
            cursor.execute(query, (str(days),))
            deleted_count = cursor.rowcount
            cursor.execute("PRAGMA auto_vacuum;")
            auto_vacuum_mode = cursor.fetchone()
            if auto_vacuum_mode is not None and int(auto_vacuum_mode[0]) == 2:
                cursor.execute("PRAGMA incremental_vacuum;")
            return deleted_count

    def save_order_history(self, account_id: int, orders: list[OrderTransactionDTO]) -> int:
        """Persist or update order transactions for an account."""
        if not orders:
            return 0
        query = """
            INSERT INTO order_history (
                account_id, order_id, ordered_date, description, amount,
                currency, order_state, transaction_status, piid, user_id,
                email, country, line_items_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id, order_id) DO UPDATE SET
                ordered_date = excluded.ordered_date,
                description = excluded.description,
                amount = excluded.amount,
                currency = excluded.currency,
                order_state = excluded.order_state,
                transaction_status = excluded.transaction_status,
                piid = excluded.piid,
                user_id = excluded.user_id,
                email = excluded.email,
                country = excluded.country,
                line_items_json = excluded.line_items_json,
                synced_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now');
        """
        rows = [
            (
                account_id,
                order.order_id,
                _format_datetime(order.ordered_date),
                order.description,
                order.amount,
                order.currency,
                str(order.order_state.value),
                order.transaction_status,
                order.piid,
                order.user_id,
                order.email,
                order.country,
                _serialize_line_items(order.line_items),
            )
            for order in orders
        ]
        with transaction(self._conn) as cursor:
            cursor.executemany(query, rows)
            return len(rows)

    def get_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        """Retrieve stored order history for an account ordered by date descending."""
        query = """
            SELECT order_id, ordered_date, description, amount, currency,
                   order_state, transaction_status, piid, user_id, email,
                   country, line_items_json
            FROM order_history
            WHERE account_id = ?
            ORDER BY ordered_date DESC;
        """
        cursor = self._conn.cursor()
        try:
            cursor.execute(query, (account_id,))
            rows = cursor.fetchall()
            results: list[OrderTransactionDTO] = []
            for row in rows:
                state_str = str(row["order_state"]).upper()
                try:
                    order_state = OrderState(state_str)
                except ValueError:
                    order_state = OrderState.UNKNOWN
                results.append(
                    OrderTransactionDTO(
                        order_id=str(row["order_id"]),
                        ordered_date=_parse_datetime(row["ordered_date"]) or datetime.now(UTC),
                        description=str(row["description"]),
                        amount=float(row["amount"]),
                        currency=str(row["currency"]),
                        order_state=order_state,
                        transaction_status=int(row["transaction_status"]),
                        piid=str(row["piid"]) if row["piid"] else None,
                        user_id=str(row["user_id"]) if row["user_id"] else None,
                        email=str(row["email"]) if row["email"] else None,
                        country=str(row["country"]) if row["country"] else None,
                        line_items=_deserialize_line_items(row["line_items_json"]),
                    )
                )
            return results
        finally:
            cursor.close()
