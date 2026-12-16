"""Referencia al archivo de origen sin datos del paciente.

Los nombres de archivo de los equipos llevan apellidos, nombre y fecha de nacimiento
(p. ej. ``APELLIDO_NOMBRE_20260226_..._OD_OCT.opt``). No deben ir dentro del DICOM.
En su lugar se escribe una huella corta del nombre más su extensión: basta para
encontrar el archivo en el equipo (calculando la misma huella) y no revela a nadie.
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def source_ref(source_file: str | Path) -> str:
    """Devuelve ``sha256:<16 hex>.<ext>`` del nombre del archivo, o "" si no hay nombre."""
    name = Path(str(source_file)).name if source_file else ""
    if not name:
        return ""
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    ext = Path(name).suffix.lower().lstrip(".")
    return f"sha256:{digest}.{ext}" if ext else f"sha256:{digest}"
