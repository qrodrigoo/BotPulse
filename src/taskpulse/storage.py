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

    def count_completed_since(self, since: datetime) -> int:
        """Conta quantas tarefas concluídas ocorreram desde o instante informado."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM task_runs
                WHERE status = 'completed' AND created_at >= ?
                """,
                (since.isoformat(),),
            ).fetchone()
        return int(row[0]) if row else 0

    def can_run_more(self, max_per_hour: int, max_per_day: int) -> tuple[bool, str]:
        """Verifica se ainda há cota disponível na hora e no dia atuais."""
        now = datetime.now(timezone.utc)
        last_hour = self.count_completed_since(now - timedelta(hours=1))
        if last_hour >= max_per_hour:
            return False, f"Limite horário atingido ({last_hour}/{max_per_hour})."

        start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today = self.count_completed_since(start_of_day)
        if today >= max_per_day:
            return False, f"Limite diário atingido ({today}/{max_per_day})."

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
