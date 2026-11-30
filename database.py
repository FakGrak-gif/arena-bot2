import sqlite3
import threading

DB_PATH = "economy.db"
_lock = threading.Lock()

def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS wallets (
            user_id INTEGER PRIMARY KEY,
            balance INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_id INTEGER,
            to_id INTEGER,
            amount INTEGER NOT NULL,
            kind TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS cooldowns (
            user_id INTEGER,
            command TEXT,
            expires_at REAL,
            PRIMARY KEY (user_id, command)
        );
        """)

def ensure_wallet(user_id: int):
    with get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO wallets (user_id, balance) VALUES (?, 0)", (user_id,))

def get_balance(user_id: int) -> int:
    ensure_wallet(user_id)
    with get_conn() as conn:
        row = conn.execute("SELECT balance FROM wallets WHERE user_id = ?", (user_id,)).fetchone()
        return row["balance"] if row else 0

def add_balance(user_id: int, amount: int, kind: str = "credit", from_id=None):
    """Атомарно прибавляет сумму. Возвращает новый баланс."""
    ensure_wallet(user_id)
    with get_conn() as conn:
        conn.execute("UPDATE wallets SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
        conn.execute(
            "INSERT INTO transactions (from_id, to_id, amount, kind) VALUES (?, ?, ?, ?)",
            (from_id, user_id, amount, kind)
        )
    return get_balance(user_id)

def try_transfer(from_id: int, to_id: int, amount: int) -> bool:
    """Атомарный перевод. True — успех, False — недостаточно средств."""
    if amount <= 0 or from_id == to_id:
        return False
    ensure_wallet(from_id)
    ensure_wallet(to_id)
    with _lock:
        conn = get_conn()
        try:
            with conn:  # транзакция
                cur = conn.execute(
                    "UPDATE wallets SET balance = balance - ? WHERE user_id = ? AND balance >= ?",
                    (amount, from_id, amount)
                )
                if cur.rowcount == 0:
                    return False
                conn.execute(
                    "UPDATE wallets SET balance = balance + ? WHERE user_id = ?",
                    (amount, to_id)
                )
                conn.execute(
                    "INSERT INTO transactions (from_id, to_id, amount, kind) VALUES (?, ?, ?, 'transfer')",
                    (from_id, to_id, amount)
                )
            return True
        finally:
            conn.close()

def top_balances(limit: int = 10):
    with get_conn() as conn:
        return conn.execute(
            "SELECT user_id, balance FROM wallets ORDER BY balance DESC LIMIT ?", (limit,)
        ).fetchall()

def set_cooldown(user_id: int, command: str, expires_at: float):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cooldowns (user_id, command, expires_at) VALUES (?, ?, ?)",
            (user_id, command, expires_at)
        )

def get_cooldown(user_id: int, command: str) -> float:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT expires_at FROM cooldowns WHERE user_id = ? AND command = ?",
            (user_id, command)
        ).fetchone()
        return row["expires_at"] if row else 0.0

def clear_cooldown(user_id: int, command: str):
    with get_conn() as conn:
        conn.execute("DELETE FROM cooldowns WHERE user_id = ? AND command = ?", (user_id, command))
