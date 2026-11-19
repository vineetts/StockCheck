"""Versioned schema migrations. Append new versions; never edit an applied one."""

MIGRATIONS: list[tuple[int, list[str]]] = [
    (1, [
        """CREATE TABLE IF NOT EXISTS cache (
            key TEXT PRIMARY KEY,
            fetched_at TEXT NOT NULL,
            ttl_s INTEGER NOT NULL,
            payload_json TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            progress TEXT,
            started_at TEXT,
            ended_at TEXT,
            result_json TEXT,
            error TEXT
        )""",
    ]),
    (2, [
        """CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
            units REAL NOT NULL CHECK (units > 0),
            price REAL NOT NULL CHECK (price >= 0),
            brokerage REAL NOT NULL DEFAULT 0,
            currency TEXT NOT NULL,
            fx_rate REAL,
            notes TEXT,
            source_file TEXT,
            imported_at TEXT NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS trades_symbol_date ON trades (symbol, trade_date)",
        """CREATE TABLE IF NOT EXISTS whatifs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            buy_date TEXT NOT NULL,
            amount REAL,
            units REAL,
            sell_date TEXT,
            projection_date TEXT,
            bear REAL,
            base REAL,
            bull REAL,
            created_at TEXT NOT NULL
        )""",
    ]),
]
