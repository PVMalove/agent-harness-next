"""Решения по причинам блокировки hooks целевого проекта (ADR 0041, issue #1036).

Каждый ``reason_code`` из ``harness/project/hooks/hook_response.py`` записан ровно в одной таблице:
``HOOK_FAILURE_MODES`` связывает проанализированный режим отказа с записью каталога FMEA, у
которой есть сценарий восстановления и автоматический тест; ``NO_RECOVERY`` называет причину,
по которой сценария восстановления нет и блокировка остаётся без remedy-шага.

Хуки работают на stdlib Python 3.9 и этот пакет не импортируют: из ``HOOK_FAILURE_MODES`` и
каталога ``scripts/fmea_catalog.py generate`` строит модуль
``harness/project/hooks/hook_fmea.py``.
"""

from __future__ import annotations

from harness.fmea.ids import FmeaId

# reason_code -> режим отказа каталога; порядок задаёт порядок ``HOOK_FMEA``.
HOOK_FAILURE_MODES: dict[str, FmeaId] = {}

# reason_code -> why the block has no recovery scenario.
NO_RECOVERY: dict[str, str] = {}
