from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_amount_to_cents(raw: str, min_cents: int = 1, max_cents: int = 1_000_000) -> int:
    cleaned = raw.strip().replace("$", "").replace(",", "")
    if not cleaned:
        raise ValueError("Amount cannot be empty.")
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError("Invalid number format.") from exc
    if dec.is_nan() or dec.is_infinite():
        raise ValueError("Invalid amount.")
    cents = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents < min_cents:
        raise ValueError(f"Minimum amount is {format_cents(min_cents)}.")
    if cents > max_cents:
        raise ValueError(f"Maximum amount is {format_cents(max_cents)}.")
    return cents


def format_cents(cents: int, symbol: str = "$") -> str:
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    return f"{sign}{symbol}{abs_cents // 100}.{abs_cents % 100:02d}"


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id       INTEGER PRIMARY KEY,
                    username      TEXT,
                    full_name     TEXT NOT NULL,
                    balance_cents INTEGER NOT NULL DEFAULT 0 CHECK (balance_cents >= 0),
                    created_at    TEXT NOT NULL,
                    updated_at    TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS products (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    name        TEXT NOT NULL,
                    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
                    description TEXT NOT NULL DEFAULT '',
                    is_active   INTEGER NOT NULL DEFAULT 1,
                    created_at  TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS topups (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id             INTEGER NOT NULL,
                    amount_cents        INTEGER NOT NULL CHECK (amount_cents > 0),
                    proof_text          TEXT NOT NULL DEFAULT '',
                    proof_photo_file_id TEXT,
                    status              TEXT NOT NULL DEFAULT 'pending'
                                        CHECK (status IN ('pending', 'approved', 'rejected')),
                    created_at          TEXT NOT NULL,
                    resolved_at         TEXT,
                    resolved_by         INTEGER,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id          INTEGER NOT NULL,
                    product_id       INTEGER NOT NULL,
                    product_name     TEXT NOT NULL,
                    quantity         INTEGER NOT NULL CHECK (quantity > 0),
                    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents > 0),
                    total_cents      INTEGER NOT NULL CHECK (total_cents > 0),
                    customer_note    TEXT NOT NULL DEFAULT '',
                    status           TEXT NOT NULL DEFAULT 'pending'
                                     CHECK (status IN ('pending', 'approved', 'rejected')),
                    created_at       TEXT NOT NULL,
                    resolved_at      TEXT,
                    resolved_by      INTEGER,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                );
                """
            )

            count = conn.execute("SELECT COUNT(*) FROM products;").fetchone()[0]
            if count == 0:
                now = utc_now_iso()
                sample_products = [
                    ("Sample Service A", 200, "Edit or replace with /addproduct and /delproduct."),
                    ("Sample Service B", 500, "Digital package delivered after owner approval."),
                    ("Sample Service C", 1000, "Custom request — include details in your order note."),
                ]
                conn.executemany(
                    "INSERT INTO products (name, price_cents, description, is_active, created_at) VALUES (?, ?, ?, 1, ?);",
                    [(name, price, desc, now) for name, price, desc in sample_products],
                )

    def upsert_user(self, user_id: int, username: str | None, full_name: str) -> dict[str, Any]:
        now = utc_now_iso()
        clean_name = (full_name or "User").strip()[:200]
        clean_username = (username or "").strip() or None
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, username, full_name, balance_cents, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    full_name = excluded.full_name,
                    updated_at = excluded.updated_at;
                """,
                (user_id, clean_username, clean_name, now, now),
            )
            row = conn.execute("SELECT * FROM users WHERE user_id = ?;", (user_id,)).fetchone()
            return dict(row)

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?;", (user_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_user_approved_order_count(self, user_id: int) -> int:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE user_id = ? AND status = 'approved';",
                (user_id,),
            ).fetchone()
            return int(row[0])
        finally:
            conn.close()

    def list_products(self, active_only: bool = True) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if active_only:
                rows = conn.execute(
                    "SELECT * FROM products WHERE is_active = 1 ORDER BY id ASC;"
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM products ORDER BY id ASC;").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_product(self, product_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM products WHERE id = ? AND is_active = 1;", (product_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def add_product(self, name: str, price_cents: int, description: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        with self._transaction() as conn:
            cur = conn.execute(
                "INSERT INTO products (name, price_cents, description, is_active, created_at) VALUES (?, ?, ?, 1, ?);",
                (name.strip()[:120], price_cents, description.strip()[:500], now),
            )
            row = conn.execute("SELECT * FROM products WHERE id = ?;", (cur.lastrowid,)).fetchone()
            return dict(row)

    def deactivate_product(self, product_id: int) -> bool:
        with self._transaction() as conn:
            cur = conn.execute(
                "UPDATE products SET is_active = 0 WHERE id = ? AND is_active = 1;",
                (product_id,),
            )
            return cur.rowcount == 1

    def create_topup(
        self,
        user_id: int,
        amount_cents: int,
        proof_text: str = "",
        proof_photo_file_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO topups (user_id, amount_cents, proof_text, proof_photo_file_id, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?);
                """,
                (user_id, amount_cents, proof_text.strip()[:500], proof_photo_file_id, now),
            )
            row = conn.execute("SELECT * FROM topups WHERE id = ?;", (cur.lastrowid,)).fetchone()
            return dict(row)

    def resolve_topup(self, topup_id: int, action: str, admin_id: int) -> tuple[bool, dict[str, Any] | None, int | None]:
        """Atomically approve or reject a pending top-up.
        Returns (changed, topup_row, new_balance_cents).
        """
        if action not in ("approve", "reject"):
            raise ValueError("Invalid action.")
        new_status = "approved" if action == "approve" else "rejected"
        now = utc_now_iso()

        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE topups
                SET status = ?, resolved_at = ?, resolved_by = ?
                WHERE id = ? AND status = 'pending';
                """,
                (new_status, now, admin_id, topup_id),
            )
            row = conn.execute("SELECT * FROM topups WHERE id = ?;", (topup_id,)).fetchone()
            if cur.rowcount != 1:
                return False, (dict(row) if row else None), None

            topup = dict(row)
            if new_status == "approved":
                conn.execute(
                    """
                    UPDATE users
                    SET balance_cents = balance_cents + ?, updated_at = ?
                    WHERE user_id = ?;
                    """,
                    (topup["amount_cents"], now, topup["user_id"]),
                )
            bal_row = conn.execute(
                "SELECT balance_cents FROM users WHERE user_id = ?;", (topup["user_id"],)
            ).fetchone()
            return True, topup, int(bal_row[0])

    def create_order(
        self,
        user_id: int,
        product_id: int,
        quantity: int,
        customer_note: str = "",
    ) -> tuple[bool, str, dict[str, Any] | None, int | None]:
        """Atomically verify wallet balance, deduct total_cents, and insert a pending order.
        Returns (ok, error_or_ok_msg, order_row, new_balance_cents).
        """
        if quantity < 1 or quantity > 100:
            return False, "Quantity must be between 1 and 100.", None, None
        now = utc_now_iso()

        with self._transaction() as conn:
            prod = conn.execute(
                "SELECT * FROM products WHERE id = ? AND is_active = 1;", (product_id,)
            ).fetchone()
            if not prod:
                return False, "Product is no longer available.", None, None

            total_cents = int(prod["price_cents"]) * quantity
            debit = conn.execute(
                """
                UPDATE users
                SET balance_cents = balance_cents - ?, updated_at = ?
                WHERE user_id = ? AND balance_cents >= ?;
                """,
                (total_cents, now, user_id, total_cents),
            )
            if debit.rowcount != 1:
                bal_row = conn.execute(
                    "SELECT balance_cents FROM users WHERE user_id = ?;", (user_id,)
                ).fetchone()
                cur_bal = int(bal_row[0]) if bal_row else 0
                return False, "INSUFFICIENT_BALANCE", None, cur_bal

            cur = conn.execute(
                """
                INSERT INTO orders (
                    user_id, product_id, product_name, quantity,
                    unit_price_cents, total_cents, customer_note, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?);
                """,
                (
                    user_id,
                    int(prod["id"]),
                    str(prod["name"]),
                    quantity,
                    int(prod["price_cents"]),
                    total_cents,
                    customer_note.strip()[:500],
                    now,
                ),
            )
            order_row = dict(
                conn.execute("SELECT * FROM orders WHERE id = ?;", (cur.lastrowid,)).fetchone()
            )
            bal_row = conn.execute(
                "SELECT balance_cents FROM users WHERE user_id = ?;", (user_id,)
            ).fetchone()
            return True, "OK", order_row, int(bal_row[0])

    def resolve_order(self, order_id: int, action: str, admin_id: int) -> tuple[bool, dict[str, Any] | None, int | None]:
        """Atomically approve or reject a pending order. Refunds wallet on reject.
        Returns (changed, order_row, current_balance_cents).
        """
        if action not in ("approve", "reject"):
            raise ValueError("Invalid action.")
        new_status = "approved" if action == "approve" else "rejected"
        now = utc_now_iso()

        with self._transaction() as conn:
            cur = conn.execute(
                """
                UPDATE orders
                SET status = ?, resolved_at = ?, resolved_by = ?
                WHERE id = ? AND status = 'pending';
                """,
                (new_status, now, admin_id, order_id),
            )
            row = conn.execute("SELECT * FROM orders WHERE id = ?;", (order_id,)).fetchone()
            if cur.rowcount != 1:
                return False, (dict(row) if row else None), None

            order = dict(row)
            if new_status == "rejected":
                conn.execute(
                    """
                    UPDATE users
                    SET balance_cents = balance_cents + ?, updated_at = ?
                    WHERE user_id = ?;
                    """,
                    (order["total_cents"], now, order["user_id"]),
                )
            bal_row = conn.execute(
                "SELECT balance_cents FROM users WHERE user_id = ?;", (order["user_id"],)
            ).fetchone()
            return True, order, int(bal_row[0])

    def get_user_history(self, user_id: int, limit: int = 5) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        conn = self._connect()
        try:
            topups = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM topups WHERE user_id = ? ORDER BY id DESC LIMIT ?;",
                    (user_id, limit),
                ).fetchall()
            ]
            orders = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ?;",
                    (user_id, limit),
                ).fetchall()
            ]
            return topups, orders
        finally:
            conn.close()

    def get_pending_items(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        conn = self._connect()
        try:
            topups = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT t.*, u.username, u.full_name
                    FROM topups t
                    JOIN users u ON u.user_id = t.user_id
                    WHERE t.status = 'pending'
                    ORDER BY t.id ASC;
                    """
                ).fetchall()
            ]
            orders = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT o.*, u.username, u.full_name
                    FROM orders o
                    JOIN users u ON u.user_id = o.user_id
                    WHERE o.status = 'pending'
                    ORDER BY o.id ASC;
                    """
                ).fetchall()
            ]
            return topups, orders
        finally:
            conn.close()

    def get_stats(self) -> dict[str, int]:
        conn = self._connect()
        try:
            users_count = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0]
            total_balance = conn.execute(
                "SELECT COALESCE(SUM(balance_cents), 0) FROM users;"
            ).fetchone()[0]
            pending_topups = conn.execute(
                "SELECT COUNT(*) FROM topups WHERE status = 'pending';"
            ).fetchone()[0]
            pending_orders = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE status = 'pending';"
            ).fetchone()[0]
            approved_revenue = conn.execute(
                "SELECT COALESCE(SUM(total_cents), 0) FROM orders WHERE status = 'approved';"
            ).fetchone()[0]
            return {
                "users_count": int(users_count),
                "total_balance_cents": int(total_balance),
                "pending_topups": int(pending_topups),
                "pending_orders": int(pending_orders),
                "approved_revenue_cents": int(approved_revenue),
            }
        finally:
            conn.close()
