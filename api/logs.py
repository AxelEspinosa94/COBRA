"""Logging estructurado: una línea JSON por evento.

    log.info("invocacion_cobol", extra={"datos": {"programa": "CONSCTA", "rc": 0}})

produce

    {"ts": "2026-12-29T23:10:00.123+00:00", "nivel": "INFO", "evento": "invocacion_cobol",
     "programa": "CONSCTA", "rc": 0}

Una línea JSON por evento se puede filtrar con jq, grep o cualquier
agregador de logs sin parsear texto libre.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone


class FormatoJSON(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        cuerpo = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "nivel": record.levelname,
            "evento": record.getMessage(),
        }
        cuerpo.update(getattr(record, "datos", {}) or {})
        if record.exc_info:
            cuerpo["excepcion"] = self.formatException(record.exc_info)
        return json.dumps(cuerpo, ensure_ascii=False, default=str)


def configurar() -> logging.Logger:
    log = logging.getLogger("cobra.api")
    if not any(isinstance(h.formatter, FormatoJSON) for h in log.handlers):
        h = logging.StreamHandler()
        h.setFormatter(FormatoJSON())
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = True   # deja que pytest (caplog) también lo vea
    return log
