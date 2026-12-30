"""
Database service for storing historical metrics data
"""

import logging

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiosqlite

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    """Current UTC time as a naive datetime.

    The metric tables stamp rows with SQLite CURRENT_TIMESTAMP, which is
    UTC in the naive format the queries compare against. Building the
    windows from local time shifted every window by the host timezone
    offset, so the windows are built from UTC here and stay naive to
    match the stored format exactly.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class DatabaseService:
    def __init__(self, db_path: str = "data/costkube.db"):
        """Point the service at one SQLite file.

        The parent directory is created here, before any query runs,
        so a first run on a fresh checkout or volume does not fail on
        a missing folder. The tables themselves are created later, in
        initialize, which every caller must await before querying.
        """
        self.db_path = db_path
        # Ensure data directory exists
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    async def initialize(self):
        """Initialize database and create tables if they don't exist"""
        async with aiosqlite.connect(self.db_path) as db:
            # Create namespace metrics table
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS namespace_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    namespace TEXT NOT NULL,
                    cpu_mcores REAL NOT NULL,
                    memory_bytes REAL NOT NULL,
                    hourly_cost REAL NOT NULL,
                    monthly_cost REAL NOT NULL
                )
            """
            )

            # Create pod metrics table
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS pod_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    namespace TEXT NOT NULL,
                    pod TEXT NOT NULL,
                    cpu_mcores REAL NOT NULL,
                    memory_bytes REAL NOT NULL,
                    hourly_cost REAL NOT NULL,
                    monthly_cost REAL NOT NULL
                )
            """
            )

            # Create indexes for better query performance
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_namespace_metrics_timestamp
                ON namespace_metrics(timestamp DESC)
            """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_namespace_metrics_namespace
                ON namespace_metrics(namespace)
            """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_pod_metrics_timestamp
                ON pod_metrics(timestamp DESC)
            """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_pod_metrics_namespace
                ON pod_metrics(namespace)
            """
            )

            await db.commit()

    @staticmethod
    def _missing_fields(metric: Dict[str, Any], fields: tuple) -> List[str]:
        """Names of required fields that are absent or None in one entry."""
        return [field for field in fields if metric.get(field) is None]

    async def save_namespace_metrics(self, metrics: List[Dict[str, Any]]):
        """Save namespace metrics snapshot.

        One malformed entry is skipped with a warning instead of failing
        the whole snapshot: the valid entries still commit.
        """
        required = ("namespace", "cpu_mcores", "memory_bytes", "hourly_cost", "monthly_cost")
        async with aiosqlite.connect(self.db_path) as db:
            for index, metric in enumerate(metrics):
                missing = self._missing_fields(metric, required)
                if missing:
                    logger.warning(
                        "Skipping namespace metric %d, missing fields: %s",
                        index, ", ".join(missing),
                    )
                    continue
                await db.execute(
                    """
                    INSERT INTO namespace_metrics
                    (namespace, cpu_mcores, memory_bytes, hourly_cost, monthly_cost)
                    VALUES (?, ?, ?, ?, ?)
                """,
                    (
                        metric["namespace"],
                        metric["cpu_mcores"],
                        metric["memory_bytes"],
                        metric["hourly_cost"],
                        metric["monthly_cost"],
                    ),
                )
            await db.commit()

    async def save_pod_metrics(self, metrics: List[Dict[str, Any]]):
        """Save pod metrics snapshot.

        Malformed entries are skipped with a warning, same as namespace
        metrics, so one bad pod entry cannot lose the whole snapshot.
        """
        required = ("namespace", "pod", "cpu_mcores", "memory_bytes", "hourly_cost", "monthly_cost")
        async with aiosqlite.connect(self.db_path) as db:
            for index, metric in enumerate(metrics):
                missing = self._missing_fields(metric, required)
                if missing:
                    logger.warning(
                        "Skipping pod metric %d, missing fields: %s",
                        index, ", ".join(missing),
                    )
                    continue
                await db.execute(
                    """
                    INSERT INTO pod_metrics
                    (namespace, pod, cpu_mcores, memory_bytes, hourly_cost, monthly_cost)
                    VALUES (?, ?, ?, ?, ?, ?)
                """,
                    (
                        metric["namespace"],
                        metric["pod"],
                        metric["cpu_mcores"],
                        metric["memory_bytes"],
                        metric["hourly_cost"],
                        metric["monthly_cost"],
                    ),
                )
            await db.commit()

    async def get_namespace_history(
        self, namespace: Optional[str] = None, hours: int = 24
    ) -> List[Dict[str, Any]]:
        """Get historical namespace metrics, oldest first.

        With a namespace, only that namespace's rows come back; with
        None, every namespace in the window does. The window is the
        last `hours` hours counting back from now, and each row is a
        plain dict of the stored columns.
        """
        since = _utcnow() - timedelta(hours=hours)

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            if namespace:
                query = """
                    SELECT * FROM namespace_metrics
                    WHERE namespace = ? AND timestamp >= ?
                    ORDER BY timestamp ASC
                """
                cursor = await db.execute(query, (namespace, since))
            else:
                query = """
                    SELECT * FROM namespace_metrics
                    WHERE timestamp >= ?
                    ORDER BY timestamp ASC
                """
                cursor = await db.execute(query, (since,))

            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def get_cost_trends(self, hours: int = 168) -> Dict[str, Any]:
        """Get cost trend data for charts (default: 7 days)"""
        since = _utcnow() - timedelta(hours=hours)

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            # Get hourly aggregated costs
            query = """
                SELECT
                    datetime(timestamp, 'start of hour') as hour,
                    SUM(hourly_cost) as total_cost,
                    SUM(cpu_mcores) as total_cpu,
                    SUM(memory_bytes) as total_memory
                FROM namespace_metrics
                WHERE timestamp >= ?
                GROUP BY hour
                ORDER BY hour ASC
            """
            cursor = await db.execute(query, (since,))
            rows = await cursor.fetchall()

            return {
                "timestamps": [row["hour"] for row in rows],
                "costs": [row["total_cost"] for row in rows],
                "cpu": [row["total_cpu"] for row in rows],
                "memory": [row["total_memory"] for row in rows],
            }

    async def get_top_namespaces(
        self, limit: int = 10, hours: int = 24
    ) -> List[Dict[str, Any]]:
        """Get top namespaces by cost"""
        # SQLite treats a negative LIMIT as no limit at all, so a
        # negative limit would return every namespace instead of a
        # short top list. Clamp at zero: zero asks for an empty list,
        # and positive limits pass through untouched.
        limit = max(0, limit)
        since = _utcnow() - timedelta(hours=hours)

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            query = """
                SELECT
                    namespace,
                    AVG(hourly_cost) as avg_hourly_cost,
                    AVG(monthly_cost) as avg_monthly_cost,
                    AVG(cpu_mcores) as avg_cpu,
                    AVG(memory_bytes) as avg_memory
                FROM namespace_metrics
                WHERE timestamp >= ?
                GROUP BY namespace
                ORDER BY avg_monthly_cost DESC
                LIMIT ?
            """
            cursor = await db.execute(query, (since, limit))
            rows = await cursor.fetchall()

            return [dict(row) for row in rows]

    async def cleanup_old_data(self, days: int = 30):
        """Clean up data older than specified days"""
        cutoff = _utcnow() - timedelta(days=days)

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "DELETE FROM namespace_metrics WHERE timestamp < ?", (cutoff,)
            )
            await db.execute("DELETE FROM pod_metrics WHERE timestamp < ?", (cutoff,))
            await db.commit()


# Global database instance
db_service = DatabaseService()
