import json
import sqlite3
from typing import List, Optional, Tuple


class SQLiteStore:
    def __init__(self, db_path: str = "database.db"):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS ticker_mapping (
                    ticker TEXT PRIMARY KEY,
                    cik TEXT,
                    provider TEXT
                )
            """)
            self._ensure_financial_facts_schema(cursor)
            # Tabelle für Aktiensplits
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS stock_splits (
                    ticker TEXT,
                    date TEXT,
                    split_ratio REAL,
                    PRIMARY KEY (ticker, date)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS market_observations (
                    provider TEXT NOT NULL,
                    series TEXT NOT NULL,
                    observation_date TEXT NOT NULL,
                    available_date TEXT NOT NULL,
                    value REAL NOT NULL,
                    metadata TEXT,
                    PRIMARY KEY (provider, series, observation_date, available_date)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS market_sync_log (
                    source TEXT PRIMARY KEY,
                    synced_at TEXT NOT NULL,
                    markets_seen INTEGER NOT NULL DEFAULT 0
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS prediction_markets (
                    market_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    question TEXT NOT NULL,
                    ticker_mapping TEXT,
                    slug TEXT,
                    created_at TEXT,
                    end_date TEXT,
                    volume REAL,
                    liquidity REAL,
                    smart_money_prob REAL,
                    is_disputed INTEGER NOT NULL DEFAULT 0,
                    outcome_prices TEXT,
                    clob_token_ids TEXT,
                    metadata TEXT,
                    PRIMARY KEY (market_id, source)
                )
            """)
            columns = {
                row[1] for row in cursor.execute(
                    "PRAGMA table_info(prediction_markets)"
                ).fetchall()
            }
            for name, column_type in (
                ("slug", "TEXT"),
                ("created_at", "TEXT"),
                ("volume", "REAL"),
                ("liquidity", "REAL"),
                ("smart_money_prob", "REAL"),
                ("is_disputed", "INTEGER NOT NULL DEFAULT 0"),
                ("outcome_prices", "TEXT"),
                ("clob_token_ids", "TEXT"),
            ):
                if name not in columns:
                    cursor.execute(
                        f"ALTER TABLE prediction_markets ADD COLUMN {name} {column_type}"
                    )
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS prediction_history (
                    market_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    probability REAL NOT NULL,
                    volume REAL,
                    smart_money_prob REAL,
                    liquidity REAL,
                    is_disputed INTEGER,
                    PRIMARY KEY (market_id, source, timestamp)
                )
            """)
            history_columns = {
                row[1] for row in cursor.execute(
                    "PRAGMA table_info(prediction_history)"
                ).fetchall()
            }
            for name, column_type in (
                ("smart_money_prob", "REAL"),
                ("liquidity", "REAL"),
                ("is_disputed", "INTEGER"),
            ):
                if name not in history_columns:
                    cursor.execute(
                        f"ALTER TABLE prediction_history ADD COLUMN {name} {column_type}"
                    )
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS ticker_market_links (
                    ticker TEXT NOT NULL,
                    market_id TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    relation TEXT NOT NULL,
                    polarity REAL NOT NULL,
                    confidence REAL NOT NULL,
                    base_weight REAL NOT NULL,
                    PRIMARY KEY (ticker, market_id, source)
                )
            """)
            link_columns = {
                row[1] for row in cursor.execute(
                    "PRAGMA table_info(ticker_market_links)"
                ).fetchall()
            }
            if "source" not in link_columns:
                cursor.execute(
                    "ALTER TABLE ticker_market_links RENAME TO ticker_market_links_legacy"
                )
                cursor.execute("""
                    CREATE TABLE ticker_market_links (
                        ticker TEXT NOT NULL,
                        market_id TEXT NOT NULL,
                        source TEXT NOT NULL DEFAULT '',
                        relation TEXT NOT NULL,
                        polarity REAL NOT NULL,
                        confidence REAL NOT NULL,
                        base_weight REAL NOT NULL,
                        PRIMARY KEY (ticker, market_id, source)
                    )
                """)
                cursor.execute("""
                    INSERT INTO ticker_market_links
                    (ticker, market_id, source, relation, polarity, confidence, base_weight)
                    SELECT ticker, market_id, '', relation, polarity, confidence, base_weight
                    FROM ticker_market_links_legacy
                """)
                cursor.execute("DROP TABLE ticker_market_links_legacy")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS insider_trades (
                    ticker TEXT NOT NULL,
                    person_name TEXT NOT NULL,
                    person_cik TEXT,
                    role TEXT,
                    origin TEXT,
                    influence_category TEXT,
                    influence_score REAL NOT NULL DEFAULT 0.0,
                    transaction_date TEXT NOT NULL,
                    filed TEXT NOT NULL,
                    available_date TEXT NOT NULL,
                    shares REAL,
                    price REAL,
                    value REAL,
                    shares_after REAL,
                    transaction_code TEXT,
                    form TEXT NOT NULL,
                    accession TEXT NOT NULL,
                    source TEXT NOT NULL,
                    PRIMARY KEY (ticker, person_name, transaction_date, transaction_code,
                                 form, accession, source)
                )
            """)
            conn.commit()

    @staticmethod
    def _normalize_timestamp(timestamp: str) -> str:
        """Normalize comparable timestamps to UTC before storing or querying."""
        from datetime import datetime, timezone

        value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace(
            "+00:00", "Z"
        )

    def save_prediction_markets(self, records: list[dict]) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO prediction_markets
                (market_id, source, question, ticker_mapping, slug, created_at,
                 end_date, volume, liquidity, smart_money_prob, is_disputed,
                 outcome_prices, clob_token_ids, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                (
                    str(record["market_id"]),
                    str(record["source"]),
                    str(record["question"]),
                    json.dumps(record["ticker_mapping"])
                    if isinstance(record.get("ticker_mapping"), (dict, list))
                    else record.get("ticker_mapping"),
                    record.get("slug"),
                    self._normalize_timestamp(record["created_at"])
                    if record.get("created_at") else None,
                    record.get("end_date"),
                    record.get("volume"),
                    record.get("liquidity"),
                    record.get("smart_money_prob"),
                    int(bool(record.get("is_disputed", False))),
                    json.dumps(record.get("outcome_prices", [])),
                    json.dumps(record.get("clob_token_ids", [])),
                    json.dumps(record.get("metadata", {}), sort_keys=True),
                )
                for record in records
            ])

    def get_prediction_markets(
        self, source: Optional[str] = None, ticker_mapping: Optional[str] = None
    ) -> list[dict]:
        query = """
            SELECT market_id, source, question, ticker_mapping, slug, created_at,
                   end_date, volume, liquidity, smart_money_prob, is_disputed,
                   outcome_prices, clob_token_ids, metadata
            FROM prediction_markets WHERE 1 = 1
        """
        params: list[str] = []
        if source:
            query += " AND source = ?"
            params.append(source)
        if ticker_mapping:
            query += " AND ticker_mapping LIKE ?"
            params.append(f"%{ticker_mapping}%")
        query += " ORDER BY end_date, market_id"
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(row) for row in conn.execute(query, params).fetchall()]
        for row in rows:
            if row["metadata"]:
                row["metadata"] = json.loads(row["metadata"])
            row["is_disputed"] = bool(row["is_disputed"])
            for key in ("outcome_prices", "clob_token_ids"):
                row[key] = json.loads(row[key]) if row[key] else []
            if row["ticker_mapping"]:
                try:
                    row["ticker_mapping"] = json.loads(row["ticker_mapping"])
                except json.JSONDecodeError:
                    pass
        return rows

    def save_ticker_market_link(
        self,
        ticker: str,
        market_id: str,
        relation: str,
        polarity: float,
        confidence: float,
        base_weight: float,
        source: str = "",
    ) -> None:
        if relation not in {"direct", "subsidiary", "competitor", "supply_chain"}:
            raise ValueError(f"Unbekannter Marktbeziehungstyp: {relation}")
        if polarity not in {-1.0, 0.0, 1.0}:
            raise ValueError("Polarität muss -1.0, 0.0 oder 1.0 sein.")
        if not 0 <= confidence <= 1 or base_weight < 0:
            raise ValueError("Confidence oder Basisgewicht ungültig.")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO ticker_market_links
                (ticker, market_id, source, relation, polarity, confidence, base_weight)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                ticker.upper(), market_id, source, relation, polarity, confidence, base_weight
            ))

    def get_ticker_market_links(self, ticker: str) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return [
                dict(row) for row in conn.execute(
                    "SELECT * FROM ticker_market_links WHERE ticker = ?",
                    (ticker.upper(),),
                ).fetchall()
            ]

    def get_ticker_markets_pit(self, ticker: str, as_of_timestamp: str) -> list[dict]:
        as_of = self._normalize_timestamp(as_of_timestamp)
        query = """
            SELECT pm.market_id, pm.source, pm.question, pm.slug, pm.created_at,
                   pm.end_date, pm.outcome_prices, pm.clob_token_ids,
                   pm.metadata, l.relation, l.polarity, l.confidence, l.base_weight,
                   h.timestamp AS probability_timestamp, h.probability,
                   h.volume AS history_volume, h.smart_money_prob,
                   h.liquidity, h.is_disputed
            FROM ticker_market_links AS l
            JOIN prediction_markets AS pm
              ON pm.market_id = l.market_id
             AND (
                 l.source = pm.source
                 OR (
                     l.source = ''
                     AND NOT EXISTS (
                         SELECT 1 FROM ticker_market_links AS exact_link
                         WHERE exact_link.ticker = l.ticker
                           AND exact_link.market_id = l.market_id
                           AND exact_link.source = pm.source
                     )
                 )
             )
            JOIN prediction_history AS h
              ON h.market_id = pm.market_id AND h.source = pm.source
            WHERE l.ticker = ?
              AND pm.created_at IS NOT NULL AND pm.created_at <= ?
              AND h.timestamp = (
                  SELECT MAX(h2.timestamp)
                  FROM prediction_history AS h2
                  WHERE h2.market_id = pm.market_id
                    AND h2.source = pm.source
                    AND h2.timestamp <= ?
              )
            ORDER BY pm.created_at, pm.market_id
        """
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(row) for row in conn.execute(
                query, (ticker.upper(), as_of, as_of)
            ).fetchall()]
        for row in rows:
            row["metadata"] = json.loads(row["metadata"]) if row["metadata"] else {}
            for key in ("outcome_prices", "clob_token_ids"):
                row[key] = json.loads(row[key]) if row[key] else []
            if row["is_disputed"] is not None:
                row["is_disputed"] = bool(row["is_disputed"])
        return rows

    def record_market_sync(
        self, source: str, synced_at: str, markets_seen: int
    ) -> None:
        if not source or markets_seen < 0:
            raise ValueError("Quelle und nicht-negative Marktzahlen sind erforderlich.")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO market_sync_log
                (source, synced_at, markets_seen) VALUES (?, ?, ?)
            """, (
                source,
                self._normalize_timestamp(synced_at),
                int(markets_seen),
            ))

    def get_latest_market_sync(self) -> Optional[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("""
                SELECT source, synced_at, markets_seen
                FROM market_sync_log ORDER BY synced_at DESC LIMIT 1
            """).fetchone()
        return dict(row) if row else None

    def save_prediction_history(self, records: list[dict]) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO prediction_history
                (market_id, source, timestamp, probability, volume,
                 smart_money_prob, liquidity, is_disputed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                (
                    str(record["market_id"]),
                    str(record["source"]),
                    self._normalize_timestamp(str(record["timestamp"])),
                    float(record["probability"]),
                    record.get("volume"),
                    record.get("smart_money_prob"),
                    record.get("liquidity"),
                    (
                        int(bool(record["is_disputed"]))
                        if record.get("is_disputed") is not None else None
                    ),
                )
                for record in records
            ])

    def get_probability_pit(
        self, market_id: str, as_of_timestamp: str, source: Optional[str] = None
    ) -> Optional[dict]:
        query = """
            SELECT market_id, source, timestamp, probability, volume,
                   smart_money_prob, liquidity, is_disputed
            FROM prediction_history
            WHERE market_id = ? AND timestamp <= ?
        """
        params: list[object] = [
            market_id, self._normalize_timestamp(as_of_timestamp)
        ]
        if source:
            query += " AND source = ?"
            params.append(source)
        query += " ORDER BY timestamp DESC LIMIT 1"
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(query, params).fetchone()
        if row is None:
            return None
        return {
            "market_id": row[0],
            "source": row[1],
            "timestamp": row[2],
            "probability": row[3],
            "volume": row[4],
            "smart_money_prob": row[5],
            "liquidity": row[6],
            "is_disputed": bool(row[7]) if row[7] is not None else None,
        }

    def get_prediction_history(
        self,
        market_id: str,
        start_timestamp: Optional[str] = None,
        end_timestamp: Optional[str] = None,
        source: Optional[str] = None,
    ) -> list[dict]:
        query = """
            SELECT market_id, source, timestamp, probability, volume,
                   smart_money_prob, liquidity, is_disputed
            FROM prediction_history WHERE market_id = ?
        """
        params: list[object] = [market_id]
        if source:
            query += " AND source = ?"
            params.append(source)
        if start_timestamp:
            query += " AND timestamp >= ?"
            params.append(self._normalize_timestamp(start_timestamp))
        if end_timestamp:
            query += " AND timestamp <= ?"
            params.append(self._normalize_timestamp(end_timestamp))
        query += " ORDER BY timestamp"
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(row) for row in conn.execute(query, params).fetchall()]
        for row in rows:
            if row["is_disputed"] is not None:
                row["is_disputed"] = bool(row["is_disputed"])
        return rows

    @staticmethod
    def _ensure_financial_facts_schema(cursor: sqlite3.Cursor) -> None:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS financial_facts (
                ticker TEXT NOT NULL,
                concept TEXT NOT NULL,
                val REAL,
                fy INTEGER,
                fp TEXT,
                start_date TEXT,
                end_date TEXT,
                filed TEXT,
                accepted TEXT,
                form TEXT,
                accession TEXT,
                provider TEXT NOT NULL,
                PRIMARY KEY (ticker, concept, fy, fp, start_date, end_date,
                             accepted, provider)
            )
        """)
        columns = {
            row[1] for row in cursor.execute(
                "PRAGMA table_info(financial_facts)"
            ).fetchall()
        }
        required = {"start_date", "end_date"}
        if required.issubset(columns):
            return

        cursor.execute("ALTER TABLE financial_facts RENAME TO financial_facts_legacy")
        cursor.execute("""
            CREATE TABLE financial_facts (
                ticker TEXT NOT NULL,
                concept TEXT NOT NULL,
                val REAL,
                fy INTEGER,
                fp TEXT,
                start_date TEXT,
                end_date TEXT,
                filed TEXT,
                accepted TEXT,
                form TEXT,
                accession TEXT,
                provider TEXT NOT NULL,
                PRIMARY KEY (ticker, concept, fy, fp, start_date, end_date,
                             accepted, provider)
            )
        """)
        cursor.execute("""
            INSERT OR IGNORE INTO financial_facts
            (ticker, concept, val, fy, fp, start_date, end_date, filed,
             accepted, form, accession, provider)
            SELECT ticker, concept, val, fy, fp, NULL, NULL, filed, accepted,
                   form, accession, provider
            FROM financial_facts_legacy
        """)
        cursor.execute("DROP TABLE financial_facts_legacy")

    def save_mapping(self, ticker: str, cik: str, provider: str = "sec"):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ticker_mapping (ticker, cik, provider) VALUES (?, ?, ?)",
                (ticker, cik, provider)
            )

    def get_cik(self, ticker: str) -> Optional[str]:
        with sqlite3.connect(self.db_path) as conn:
            res = conn.execute("SELECT cik FROM ticker_mapping WHERE ticker = ?", (ticker,)).fetchone()
            return res[0] if res else None

    def save_facts(self, records: List[Tuple]):
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO financial_facts 
                (ticker, concept, val, fy, fp, start_date, end_date, filed,
                 accepted, form, accession, provider)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, records)
            conn.commit()

    def get_pit_value(self, ticker: str, concept: str, year: int, period: str, as_of_date: Optional[str]) -> Optional[dict]:
        # Wir filtern nun primär nach dem exakten accepted-Timestamp für micro-precision PIT
        query = """
            SELECT val, filed, accepted, form, accession, start_date, end_date
            FROM financial_facts
            WHERE ticker = ? AND concept = ? AND fy = ? AND fp = ?
        """
        params = [ticker, concept, year, period]

        if as_of_date:
            if len(as_of_date) == 10:
                as_of_date = f"{as_of_date}T23:59:59"
            query += " AND accepted <= ?"
            params.append(as_of_date)

        query += " ORDER BY accepted DESC, end_date DESC, start_date DESC LIMIT 1"

        with sqlite3.connect(self.db_path) as conn:
            res = conn.execute(query, params).fetchone()
            if res:
                return {
                    "val": res[0],
                    "filed": res[1],
                    "accepted": res[2],
                    "form": res[3],
                    "accession": res[4],
                    "start": res[5],
                    "end": res[6],
                }
            return None

    def get_available_concepts(self, ticker: str) -> list[str]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT DISTINCT concept FROM financial_facts "
                "WHERE ticker = ? ORDER BY concept",
                (ticker.upper(),),
            ).fetchall()
        return [row[0] for row in rows]

    def get_financial_fact_count(self, ticker: str) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM financial_facts WHERE ticker = ?",
                (ticker.upper(),),
            ).fetchone()
        return int(row[0]) if row else 0

    def save_splits(self, records: list):
        """Erwartet eine Liste von Tuples: (ticker, date, split_ratio)"""
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO stock_splits (ticker, date, split_ratio)
                VALUES (?, ?, ?)
            """, records)
            conn.commit()

    def get_splits(self, ticker: str, as_of_date: Optional[str] = None) -> list:
        """Gibt eine Liste von Dicts mit allen Splits eines Tickers zurück."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            # Absteigend sortiert (neueste Splits zuerst)
            query = "SELECT date, split_ratio FROM stock_splits WHERE ticker = ?"
            params = [ticker]
            if as_of_date:
                query += " AND date <= ?"
                params.append(as_of_date[:10])
            query += " ORDER BY date DESC"
            res = conn.execute(query, params).fetchall()
            return [dict(row) for row in res]

    def save_market_observations(self, records: list) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO market_observations
                (provider, series, observation_date, available_date, value, metadata)
                VALUES (?, ?, ?, ?, ?, ?)
            """, records)
            conn.commit()

    def get_market_observations(
        self, provider: str, series: str, as_of_date: Optional[str] = None
    ) -> list:
        query = """
            SELECT observation_date, available_date, value, metadata
            FROM market_observations
            WHERE provider = ? AND series = ?
        """
        params = [provider, series]
        if as_of_date:
            query += " AND available_date <= ?"
            params.append(as_of_date)
        query += " ORDER BY observation_date"
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(query, params).fetchall()]

    def save_insider_trades(self, records: list) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO insider_trades
                (ticker, person_name, person_cik, role, origin, influence_category,
                 influence_score, transaction_date, filed, available_date, shares,
                 price, value, shares_after, transaction_code, form, accession, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, records)
            conn.commit()

    def get_insider_trades(
        self, ticker: str, as_of_date: Optional[str] = None,
        start_date: Optional[str] = None, end_date: Optional[str] = None,
    ) -> list:
        query = "SELECT * FROM insider_trades WHERE ticker = ?"
        params = [ticker.upper()]
        if as_of_date:
            query += " AND available_date <= ?"
            params.append(as_of_date[:10] + "T23:59:59" if len(as_of_date) == 10 else as_of_date)
        if start_date:
            query += " AND transaction_date >= ?"
            params.append(start_date[:10])
        if end_date:
            query += " AND transaction_date <= ?"
            params.append(end_date[:10])
        query += " ORDER BY transaction_date DESC, filed DESC"
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(query, params).fetchall()]

    def update_person_profile(
        self, person_name: str, origin: Optional[str],
        influence_category: Optional[str], influence_score: float,
    ) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE insider_trades
                SET origin = ?, influence_category = ?, influence_score = ?
                WHERE person_name = ?
            """, (origin, influence_category, influence_score, person_name))
            conn.commit()