"""Módulo 'Tarefas sociais' (aprovação instantânea com cotas por rede)."""

import logging
from typing import Any

from taskpulse.config import Settings
from taskpulse.storage import TaskStorage

logger = logging.getLogger(__name__)


async def run_social_cycle(
    context: Any,
    settings: Settings,
    storage: TaskStorage,
) -> int:
    """Executa um ciclo controlado de 'Tarefas sociais'.

    Retorna a quantidade de tarefas processadas neste ciclo.
    """
    if settings.dry_run:
        logger.info("[DRY-RUN] Módulo social em modo simulação.")
        storage.record_task(
            category="social",
            status="dry_run",
            details="Simulação de ciclo social",
        )
        return 0

    # Próximo passo: implementar fluxo por rede (Instagram, LinkedIn, Quora)
    # respeitando limites rigorosos por conta.
    logger.warning("Módulo social aguardando mapeamento dos seletores.")
    return 0
