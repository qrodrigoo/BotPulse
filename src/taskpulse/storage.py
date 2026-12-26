"""Persistência leve em SQLite para histórico de tarefas e controle de cotas."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3


class TaskStorage:
    """Gerencia registros de execução e limites horários/diários no SQLite."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    task_ref TEXT,
                    reward_usd REAL DEFAULT 0.0,
                    status TEXT NOT NULL,
                    details TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def record_task(
        self,
        category: str,
        status: str,
        reward_usd: float = 0.0,
        task_ref: str | None = None,
        details: str | None = None,
    ) -> None:
        """Registra uma tentativa ou conclusão de tarefa."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO task_runs (category, task_ref, reward_usd, status, details, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (category, task_ref, reward_usd, status, details, now_iso),
            )
            conn.commit()

    def count_completed_since(
        self,
        since: datetime,
        category_prefix: str | None = None,
    ) -> int:
        """Conta tarefas concluídas desde 'since' (opcionalmente filtrando por categoria)."""
        with self._connect() as conn:
            if category_prefix:
                row = conn.execute(
                    """
                    SELECT COUNT(*) FROM task_runs
                    WHERE status = 'completed' AND created_at >= ? AND category LIKE ?
                    """,
                    (since.isoformat(), f"{category_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COUNT(*) FROM task_runs
                    WHERE status = 'completed' AND created_at >= ?
                    """,
                    (since.isoformat(),),
                ).fetchone()
        return int(row[0]) if row else 0

    def can_run_more(
        self,
        max_per_hour: int,
        max_per_day: int,
        category_prefix: str | None = None,
    ) -> tuple[bool, str]:
        """Verifica se há cota disponível (0 ou menor = sem limite)."""
        now = datetime.now(timezone.utc)
        label = category_prefix.rstrip(":") if category_prefix else "geral"

        if max_per_hour > 0:
            last_hour = self.count_completed_since(
                now - timedelta(hours=1),
                category_prefix=category_prefix,
            )
            if last_hour >= max_per_hour:
                return False, f"Limite horário ({label}) atingido ({last_hour}/{max_per_hour})."

        if max_per_day > 0:
            start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            today = self.count_completed_since(
                start_of_day,
                category_prefix=category_prefix,
            )
            if today >= max_per_day:
                return False, f"Limite diário ({label}) atingido ({today}/{max_per_day})."

        return True, "OK"

    def get_summary(self) -> dict[str, float | int]:
        """Retorna totais de tarefas concluídas e valores acumulados (hoje e geral)."""
        now = datetime.now(timezone.utc)
        start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

        with self._connect() as conn:
            today_row = conn.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(reward_usd), 0.0)
                FROM task_runs
                WHERE status = 'completed' AND created_at >= ?
                """,
                (start_of_day,),
            ).fetchone()
            total_row = conn.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(reward_usd), 0.0)
                FROM task_runs
                WHERE status = 'completed'
                """
            ).fetchone()

        return {
            "today_count": int(today_row[0]) if today_row else 0,
            "today_usd": float(today_row[1]) if today_row else 0.0,
            "total_count": int(total_row[0]) if total_row else 0,
            "total_usd": float(total_row[1]) if total_row else 0.0,
        }
