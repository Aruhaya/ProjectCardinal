"""
SQLite-backed monthly API spend tracker.

Keeps a running ledger of every Gemini API call with token counts and
estimated cost in INR.  The router consults ``should_downgrade`` and
``should_block`` before dispatching to the cloud.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from config.settings import get_settings, PROJECT_ROOT
from config.constants import BUDGET_DOWNGRADE_PERCENT, BUDGET_HARD_BLOCK_PERCENT

logger = logging.getLogger("yui.brain")

# ── Pricing table (INR per 1 M tokens) ─────────────────

_PRICING: dict[str, dict[str, float]] = {
    "gemini-3.8-flash": {
        "input": 0.50,   # ₹0.50 / 1M input tokens
        "output": 2.00,  # ₹2.00 / 1M output tokens
    },
    "gemini-3.5-flash-lite": {
        "input": 0.25,
        "output": 1.00,
    },
}

# Default fallback for unknown models
_DEFAULT_PRICING = {"input": 0.50, "output": 2.00}


class BudgetTracker:
    """Tracks Gemini API spend in a local SQLite database."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            db_path = PROJECT_ROOT / "data" / "budget.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        settings = get_settings()
        self.monthly_limit_inr: float = settings.yui_monthly_budget_inr
        self.warning_percent: float = settings.yui_budget_warning_percent

        self._init_db()

    # ── Schema ──────────────────────────────────────────

    def _init_db(self) -> None:
        """Create the usage table if it doesn't exist."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_usage (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp     TEXT    NOT NULL,
                    model         TEXT    NOT NULL,
                    input_tokens  INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_inr      REAL    NOT NULL DEFAULT 0.0
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_usage_timestamp
                ON api_usage(timestamp)
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    # ── Recording ───────────────────────────────────────

    def record_usage(
        self, model: str, input_tokens: int, output_tokens: int
    ) -> float:
        """Calculate cost and insert a usage record.  Returns the cost (INR)."""
        cost = self._calculate_cost(model, input_tokens, output_tokens)
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO api_usage (timestamp, model, input_tokens, output_tokens, cost_inr)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now, model, input_tokens, output_tokens, cost),
            )

        logger.debug(
            "Recorded usage: model=%s in=%d out=%d cost=₹%.6f",
            model, input_tokens, output_tokens, cost,
        )
        return cost

    # ── Queries ─────────────────────────────────────────

    def get_monthly_spend(self) -> float:
        """Sum ``cost_inr`` for the current calendar month (UTC)."""
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_inr), 0) FROM api_usage WHERE timestamp >= ?",
                (month_start.isoformat(),),
            ).fetchone()

        return float(row[0]) if row else 0.0

    def get_budget_status(self) -> dict:
        """Return a full budget status snapshot."""
        spent = self.get_monthly_spend()
        percent = (spent / self.monthly_limit_inr * 100) if self.monthly_limit_inr else 0.0

        return {
            "spent": round(spent, 2),
            "limit": self.monthly_limit_inr,
            "percent": round(percent, 2),
            "is_warning": percent >= self.warning_percent,
            "is_blocked": percent >= BUDGET_HARD_BLOCK_PERCENT,
        }

    def should_downgrade(self) -> bool:
        """True when spend has reached the warning / downgrade threshold."""
        spent = self.get_monthly_spend()
        percent = (spent / self.monthly_limit_inr * 100) if self.monthly_limit_inr else 0.0
        return percent >= BUDGET_DOWNGRADE_PERCENT

    def should_block(self) -> bool:
        """True when spend has hit or exceeded the monthly hard limit."""
        spent = self.get_monthly_spend()
        percent = (spent / self.monthly_limit_inr * 100) if self.monthly_limit_inr else 0.0
        return percent >= BUDGET_HARD_BLOCK_PERCENT

    # ── Detailed stats (optional convenience) ───────────

    def get_usage_breakdown(self) -> list[dict]:
        """Per-model breakdown for the current month."""
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT model,
                       COUNT(*)               AS calls,
                       SUM(input_tokens)       AS total_input,
                       SUM(output_tokens)      AS total_output,
                       SUM(cost_inr)           AS total_cost
                FROM api_usage
                WHERE timestamp >= ?
                GROUP BY model
                ORDER BY total_cost DESC
                """,
                (month_start.isoformat(),),
            ).fetchall()

        return [
            {
                "model": r[0],
                "calls": r[1],
                "input_tokens": r[2],
                "output_tokens": r[3],
                "cost_inr": round(r[4], 4),
            }
            for r in rows
        ]

    # ── Internal ────────────────────────────────────────

    @staticmethod
    def _calculate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
        """Compute cost in INR based on the pricing table."""
        pricing = _PRICING.get(model, _DEFAULT_PRICING)
        cost_input = (input_tokens / 1_000_000) * pricing["input"]
        cost_output = (output_tokens / 1_000_000) * pricing["output"]
        return cost_input + cost_output
