# SPDX-License-Identifier: Apache-2.0
"""Datos nativos del Revo FC130: su base ``SOCT.db`` y la carpeta de cada examen. Sólo lectura.

El Revo guarda cada examen en ``<storage>\\AAAA\\M\\D\\HHMMSS\\`` con ``analysis.dat``, ``params.dat``,
``remarks.dat``…: los mismos chunks que junta el ``.opt`` exportado. Así se puede leer una topografía aunque nadie
la haya exportado.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_DB = r"C:\SOCT_DATA\SOCT.db"  # REVO_SOCT_DB la cambia
EYE_CODE = {"L": 1, "R": 2}  # exams.eye
BIOMETRY_KIND = (4, 2)  # exams.kind, exams.param1
TOPOGRAPHY_KIND = (1, 4, 7)  # exams.kind, param1, param2
MATCH_TOLERANCE_MS = 5_000  # la hora del nombre de archivo es la de adquisición, al segundo
NATIVE_FILES = ("analysis.dat", "params.dat", "remarks.dat")


@dataclass
class NativeExam:
    folder: Path
    acquired: dt.datetime

    @property
    def stamp(self) -> str:
        return self.acquired.strftime("%Y%m%d_%H%M%S")

    def read_blob(self) -> bytes:
        """Chunks del examen juntos, como en un ``.opt`` (``parse_opt_chunks`` los lee igual)."""
        return b"".join((self.folder / f).read_bytes() for f in NATIVE_FILES if (self.folder / f).exists())


def _connect(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)


def _ms(day: str, time: str) -> int:
    return int(dt.datetime.strptime(f"{day}{time[:6]}", "%Y%m%d%H%M%S").timestamp() * 1000)


def find_exam_time(guid_text: bytes, db: Path | None = None) -> dt.datetime | None:
    """Hora de adquisición del examen cuyo ``exams.guid`` aparece en ``guid_text`` (chunk PARAMS del .opt).

    El StudyInstanceUID del Revo lleva la hora de la visita, común a todas sus tomas; la de cada toma sólo está en
    ``SOCT.db``. None si no hay base, GUID o coincidencia única.
    """
    db = db or Path(os.environ.get("REVO_SOCT_DB", DEFAULT_DB))
    if not guid_text or not db.exists():
        return None
    try:
        con = _connect(db)
        try:
            rows = con.execute("select guid, datetime from exams where length(guid) > 16").fetchall()
        finally:
            con.close()
    except sqlite3.Error as e:
        logger.warning("SOCT.db no se pudo leer: %s", e)
        return None
    hits = {ms for guid, ms in rows if str(guid).encode("ascii", "ignore") in guid_text}
    return dt.datetime.fromtimestamp(hits.pop() / 1000) if len(hits) == 1 else None


def find_topography_for_biometry(
    study_date: str, study_time: str, laterality: str, db: Path | None = None
) -> NativeExam | None:
    """Topografía del mismo paciente, ojo y día que la biometría adquirida en ``study_date`` ``study_time``.

    La biometría se ubica en ``SOCT.db`` por su hora de adquisición y ojo (±5 s); de ahí sale el paciente.
    Devuelve la topografía de ese día más cercana en hora, o None si no hay base, biometría o topografía.
    """
    db = db or Path(os.environ.get("REVO_SOCT_DB", DEFAULT_DB))
    eye = EYE_CODE.get(laterality)
    if eye is None or not study_date or not study_time or not db.exists():
        return None
    try:
        t = _ms(study_date, study_time)
    except ValueError:
        return None
    try:
        con = _connect(db)
    except sqlite3.Error as e:
        logger.warning("SOCT.db no se pudo abrir: %s", e)
        return None
    try:
        bio = con.execute(
            "select patient from exams where kind=? and param1=? and eye=? and abs(datetime-?)<=? "
            "order by abs(datetime-?) limit 1",
            (*BIOMETRY_KIND, eye, t, MATCH_TOLERANCE_MS, t),
        ).fetchone()
        if not bio:
            return None
        day0 = _ms(study_date, "000000")
        rows = con.execute(
            "select e.datetime, e.path, s.location from exams e left join storages s on s.id = e.storage "
            "where e.patient=? and e.eye=? and e.kind=? and e.param1=? and e.param2=? and e.datetime>=? and e.datetime<?",
            (bio[0], eye, *TOPOGRAPHY_KIND, day0, day0 + 86_400_000),
        ).fetchall()
    except sqlite3.Error as e:
        logger.warning("SOCT.db no se pudo leer: %s", e)
        return None
    finally:
        con.close()
    best = None
    for ms, path, location in sorted(rows, key=lambda r: abs(r[0] - t)):
        folder = Path(str(location).rstrip("\\/") if location else db.parent) / str(path or "").strip("\\/")
        if (folder / "analysis.dat").exists():
            best = NativeExam(folder, dt.datetime.fromtimestamp(ms / 1000))
            break
    return best
