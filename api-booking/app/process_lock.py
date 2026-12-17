"""Candado entre procesos basado en archivo (funciona en Windows y Linux).

Si otro proceso (otro worker de uvicorn) tiene el candado, acquire() devuelve False al instante.
El sistema operativo lo libera solo si el proceso termina inesperadamente.
"""
import logging
from pathlib import Path

import portalocker

logger = logging.getLogger("ganz_api")


class ProcessLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock: portalocker.Lock | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = portalocker.Lock(str(self.path), mode="a", timeout=0, fail_when_locked=True)
        try:
            lock.acquire()
        except (portalocker.exceptions.AlreadyLocked, portalocker.exceptions.LockException):
            return False
        self._lock = lock
        return True

    def release(self) -> None:
        if self._lock is not None:
            try:
                self._lock.release()
            except Exception:
                logger.warning("No se pudo liberar el candado %s", self.path.name)
            self._lock = None
