# transducin/opt_extractor.py
# SPDX-License-Identifier: Apache-2.0
#
# Extractor de OCTClinicalData desde archivos .opt del Revo FC130 (Optopol).
#
# ═══════════════════════════════════════════════════════════════════════════
# ANÁLISIS DEL FORMATO BINARIO .opt (Revo FC130)
# ═══════════════════════════════════════════════════════════════════════════
#
# Estructura contenedor:
#   Secuencia de chunks: magic(4) + name_len(4) + name(n) + null(1) +
#                        checksum(4) + data_sz(4) + data_sz_dup(4) + data
#   Magic principal: a5 a5 a5 ff
#   Magics alternativos en sub-chunks: 55 a5 aa ff, 5a 5a 5a ff
#
# Chunks top-level identificados:
#   PATIENT.DAT  — datos del paciente
#     Status: ENCRIPTADO — no hay plaintext legible en ninguna prueba
#     Contiene sub-chunk "PATIENT" con datos demográficos cifrados
#   PARAMS.DAT   — parámetros de adquisición
#     Status: COMPRIMIDO con zlib (header 78 01 o 78 9c)
#     Contiene sub-chunk "PARAMS" con floats de dimensiones del scan
#   PREVIEW.DAT  — imagen de previsualización
#     Status: JPEG comprimido (~580KB típico)
#   OCTPARAMS / TRAJ / FNDSPREVIEWPARAMS — sub-params adicionales
#
# ═══════════════════════════════════════════════════════════════════════════
# ESTRATEGIA DE EXTRACCIÓN — 3 niveles de confianza
# ═══════════════════════════════════════════════════════════════════════════
#
# CONFIRMED  — extraídos y validados del filename (fuente fiable):
#   laterality   (OD→R, OS→L)
#   study_date   (YYYYMMDD del timestamp en nombre)
#   study_time   (HHMMSS)
#   study_type   (OCT, BMETR, Color_fundus, etc.)
#   patient_name (apellidos + nombre del filename)
#   noel_id      (si presente como prefijo XXXX99999999)
#
# ASSUMED    — inferidos de PARAMS.DAT descomprimido (sin validación completa):
#   scan_dimensions (ancho, alto, n_slices) — arrays de floats en el binario
#   CMT/RNFL — NO disponibles en los archivos analizados (no confirmado)
#
# UNKNOWN    — no encontrados:
#   patient_dob  (filename sin NOEL prefix no la incluye; PATIENT.DAT encriptado)
#   cmt_um       (no localizado en PARAMS.DAT descomprimido)
#   etdrs_grid   (no localizado)
#   rnfl         (no localizado)

from __future__ import annotations

import logging
import re
import struct
import zlib
from pathlib import Path

from transducin.clinical_data import OCTClinicalData
from transducin.noel_id import is_valid_noel

logger = logging.getLogger(__name__)

# ── Constantes del formato .opt ─────────────────────────────────────────────

_MAGIC_MAIN = b"\xa5\xa5\xa5\xff"
_MAGIC_ALT1 = b"\x55\xa5\xaa\xff"
_MAGIC_ALT2 = b"ZZZ\xff"
_ALL_MAGIC = {_MAGIC_MAIN, _MAGIC_ALT1, _MAGIC_ALT2}

# ── Parsing del filename Revo FC130 ─────────────────────────────────────────
# Formatos observados (el TYPE puede contener underscores, e.g. "Color_fundus"):
#   Sin NOEL: APELLIDOS_NOMBRES_YYYYMMDD_HHMMSS_LAT_TYPE.opt
#   Con NOEL: NOELID_APELLIDOS_NOMBRES_YYYYMMDD_HHMMSS_TYPE_LAT.opt  ← orden distinto

_NOEL_PREFIX = re.compile(r"^([A-Z]{3,4}\d{8})_(.+)$", re.IGNORECASE)
_DATE_RE = re.compile(r"\d{8}")
_TIME_RE = re.compile(r"\d{6}")
_LAT_RE = re.compile(r"^(OD|OS|R|L)$", re.IGNORECASE)

_LAT_MAP = {"OD": "R", "OS": "L", "R": "R", "L": "L"}

_TYPE_MAP = {
    "OCT": "macular",
    "COLOR_FUNDUS": "fundus",
    "COLORFUNDUS": "fundus",
    "BMETR": "biometry",
    "ANGIO": "angio",
    "TOPO": "anterior",
    "ANTERIOR": "anterior",
    "RNFL": "rnfl",
    "OPTIC": "optic_nerve",
}

_FILENAME_KEYWORDS: dict[str, str] = {
    "biometr": "biometry",
    "bmetr": "biometry",
    "calculo": "biometry",
    "lio": "biometry",
    "topo": "anterior",
    "topogr": "anterior",
    "macula": "macular",
    "nervio": "optic_nerve",
    "nerve": "optic_nerve",
    "optic": "optic_nerve",
    "disco": "optic_nerve",
    "disc": "optic_nerve",
    "angio": "angio",
    "wide": "wide_field",
    "ultra": "ultra_wide",
}


# Revo "Wide Field" de segmento anterior (córnea): 8 posiciones × 2560 A-scans, 8 mm, 3.724 µm/px
# (profundidad ≈ 3.7 mm). El Wide Field retiniano documentado es de 12 mm a 2.8 µm/px.
# Regla inferida de archivos propios Revo FC130 v21.5.0 (2 volúmenes); ajustar con más ejemplos.
_ANTERIOR_AXIAL_UM_MIN = 3.3
_ANTERIOR_MAX_WIDTH_MM = 10.0


# Volúmenes de pocas posiciones del módulo de segmento anterior / topografía corneal (p. ej. 28 cortes de
# 1024 A-scans, hallazgo 10-dic-2026): llegaban con tipo «OCT» del nombre de archivo → «macular» y el SR
# medía «grosor foveal» sobre la córnea (~750 µm). La resolución axial del módulo anterior (≥3.3 µm/px) no
# la usa ningún protocolo de retina del Revo (2.6–2.8 µm/px), así que basta con ella.
_ANTERIOR_MAX_FRAMES = 100


def is_anterior_volume(params: dict) -> bool:
    """True si un volumen de pocas posiciones tiene la resolución axial del módulo de segmento anterior."""
    axial = params.get("axial_um")
    n_frames = params.get("n_bscans") or 0
    return bool(axial and axial >= _ANTERIOR_AXIAL_UM_MIN and 0 < n_frames < _ANTERIOR_MAX_FRAMES)


# Calidad mínima para medir disco (Revo): SQI por corte en 0–1. Datos reales 2026-12-13: los cubos
# buenos tienen SQI media ≥ 0.55 y ≤ 7 % de cortes < 0.5; los malos, media < 0.5 y ≥ 90 % de cortes < 0.5.
_DISC_SQI_MEAN_MIN = 0.5
# Widefield 3D del Revo: 12 mm (el cubo macular «Retina 3D» es de 10 mm)
_WIDE_3D_MIN_WIDTH_MM = 11.0
_DISC_SQI_BAD_FRAC_MAX = 0.5


class _DiscNotMeasured(Exception):
    """Corta el cálculo de disco por calidad o disco no marcado (no es un error)."""


def disc_quality_problem(sqi, disc_marked: bool) -> str:
    """Motivo para no medir el disco ("" si se puede medir)."""
    if not disc_marked:
        return "disc_not_marked"  # DMARKERS no marca el disco en suficientes cortes
    if (
        sqi is not None
        and len(sqi) > 0
        and (float(sqi.mean()) < _DISC_SQI_MEAN_MIN or float((sqi < 0.5).mean()) > _DISC_SQI_BAD_FRAC_MAX)
    ):
        return "low_signal_quality"
    return ""


def estimate_qi(sqi_mean: float) -> int:
    """«QI» 0–10 del Revo a partir del SQI medio del cubo.

    Es la misma recta de la biometría (``revo_anterior``, 12 ojos). En retina y disco reproduce los que se conocen:
    disco 0.884 y 0.880 → 10, mácula 0.85 → 10 y 0.81 → 9, y deja < 4 los «QI: NG» (0.36 y 0.27). Entre 1 y 8 no
    hay ojos de disco con los que comprobarla. No vale para OCTA.
    """
    from transducin.revo_anterior import BIO_QI_OFFSET, BIO_QI_SLOPE

    return int(min(10, max(0, round(BIO_QI_SLOPE * sqi_mean + BIO_QI_OFFSET))))


def _keratometry_radius_mm(value) -> float | None:
    """K de MYOPI como radio (mm). Acepta radio (5–11 mm) o potencia (20–70 D, se convierte con 337.5 / D)."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if 5.0 <= v <= 11.0:
        return v
    if 20.0 <= v <= 70.0:
        return 337.5 / v
    return None


# Una topografía del Revo pesa ~10–25 MB; no se abren archivos más grandes (cubos de retina) al buscarla.
_TOPO_MAX_BYTES = 60_000_000


def find_topography_for_biometry(filepath: Path, cd: OCTClinicalData) -> tuple[Path, str] | None:
    """Topografía (``.opt`` con TOPOCOREL) del mismo paciente, ojo y día que la biometría; la de hora más cercana.

    Busca en la carpeta de la biometría (nombre del equipo, con hora) y en su ``processed/`` o, si la biometría ya
    está en ``processed/``, en esa carpeta (nombre estandarizado, sin hora). Devuelve (ruta, marca de adquisición).
    """
    if not cd.study_date or cd.laterality not in ("R", "L"):
        return None
    g = _parse_revo_filename(filepath.name)
    dirs = [filepath.parent]
    if filepath.parent.name == "processed":
        dirs.append(filepath.parent.parent)
    else:
        dirs.append(filepath.parent / "processed")

    def bio_seconds(t: str) -> int:
        return int(t[:2]) * 3600 + int(t[2:4]) * 60 + int(t[4:6]) if t and len(t) >= 6 and t[:6].isdigit() else 0

    t_bio = bio_seconds(cd.study_time or "")
    cands: list[tuple[int, str, Path]] = []
    for d in dirs:
        if not d.is_dir():
            continue
        for p in d.glob("*.opt"):
            if p == filepath:
                continue
            gp = _parse_revo_filename(p.name)
            if not gp or gp["date"] != cd.study_date or gp["lat"] != cd.laterality:
                continue
            by_name = bool(g and gp["apellidos"]) and (gp["apellidos"], gp["nombres"]) == (g["apellidos"], g["nombres"])
            noel = (g["noel"] if g else "") or cd.noel_id
            same = by_name or (bool(gp["noel"]) and gp["noel"] == noel)
            stamp = f"{gp['date']}_{gp['time']}" if gp["time"] else gp["date"]
            gap = abs(bio_seconds(gp["time"]) - t_bio) if gp["time"] else 86_400
            if same:
                cands.append((gap, stamp, p))
    for _gap, stamp, p in sorted(cands):
        try:
            if p.stat().st_size > _TOPO_MAX_BYTES:
                continue
            if b"TOPOCOREL" in p.read_bytes():
                return p, stamp
        except OSError:
            continue
    return None


# Cilindro mayor que esto en la topografía = medida rota (contorno mal segmentado): la K no se manda.
BIO_TOPO_MAX_CYL_D = 8.0


def _apply_topography_keratometry(cd: OCTClinicalData, filepath: Path) -> None:
    """Llena ``bio_topo_*`` con la queratometría de la topografía del mismo ojo y día.

    Primero la busca en la base del Revo (``SOCT.db``) y en la carpeta nativa del examen; si no, entre los ``.opt``
    exportados junto a la biometría. TopoTQF ≠ 1 o ausente: la K va con calidad subóptima en el SR.
    """
    from transducin import revo_anterior, revo_native
    from transducin.revo_opt_reader import extract_layer, parse_octparams, parse_opt_chunks

    native = revo_native.find_topography_for_biometry(cd.study_date, cd.study_time, cd.laterality)
    if native is not None:
        raw, stamp, origin = native.read_blob(), native.stamp, "carpeta nativa del Revo"
    else:
        found = find_topography_for_biometry(filepath, cd)
        if not found:
            cd.add_note("ASSUMED: biometría sin topografía del mismo ojo y día — sin K")
            return
        raw, stamp, origin = found[0].read_bytes(), found[1], ".opt exportado"
    chunks = parse_opt_chunks(raw)
    if "TOPOCOREL" not in chunks:
        cd.add_note(f"ASSUMED: el examen {stamp} no es una topografía — sin K")
        return
    params = parse_octparams(raw, chunks)
    top = extract_layer(raw, chunks, "TOP")
    if top is None:
        cd.add_note(f"ASSUMED: topografía {stamp} sin contorno TOP — sin K")
        return
    k = revo_anterior.compute_keratometry(top, params["axial_um"], params["lateral_um"])
    if k is None:
        cd.add_note(f"ASSUMED: topografía {stamp} sin meridianos suficientes — sin K")
        return
    if k.ks_d - k.kf_d > BIO_TOPO_MAX_CYL_D:
        cd.add_note(
            f"ASSUMED: topografía {stamp} con cilindro {k.ks_d - k.kf_d:.1f} D (> {BIO_TOPO_MAX_CYL_D:g} D) — medida rota, sin K"
        )
        return
    cd.bio_topo_km_d, cd.bio_topo_kf_d, cd.bio_topo_ks_d = k.km_d, k.kf_d, k.ks_d
    cd.bio_topo_axis_deg = k.flat_axis_deg
    cd.bio_topo_source = stamp
    cd.bio_topo_days = 0  # sólo se buscan topografías del mismo día
    cd.bio_topo_tqf = revo_anterior.topography_tqf(raw, chunks)
    cd.add_note(
        f"CONFIRMED: K de la topografía {stamp} ({origin}, {k.n_meridians} meridianos, TopoTQF={cd.bio_topo_tqf}) — "
        f"Km {k.km_d:.2f} D, Kf {k.kf_d:.2f} D, Ks {k.ks_d:.2f} D, eje {k.flat_axis_deg:.0f}°"
    )


def _apply_biometry_takes(cd: OCTClinicalData, bio) -> None:
    """Copia ACD, LT, SD, tomas válidas y pupila de ``revo_anterior.BiometrySummary`` a ``cd``.

    AL y CCT siguen saliendo de MYOPI; de las tomas solo se toman sus SD (y AL/CCT si MYOPI no los trae).
    """
    cd.biometry_n_valid = bio.n_valid
    cd.acd_mm, cd.acd_sd_mm = bio.acd_mm, bio.acd_sd_mm
    cd.lens_thickness_mm, cd.lens_thickness_sd_mm = bio.lt_mm, bio.lt_sd_mm
    cd.axial_length_sd_mm, cd.cct_sd_um = bio.al_sd_mm, bio.cct_sd_um
    if cd.axial_length_mm is None and bio.al_mm is not None and bio.lens_found:
        cd.axial_length_mm = bio.al_mm
    if cd.cct_um is None and bio.cct_um is not None:
        cd.cct_um = bio.cct_um
    cd.pupil_mm = bio.pupil_mm  # el WTW del .opt es el valor por defecto del equipo: no se manda
    if bio.qi is not None:
        cd.add_note(f"CONFIRMED: QI estimado de la biometría {bio.qi} (de TOMOSQIR/TOMOSQIC; ajustado con 12 ojos)")
        if bio.qi < 4:
            cd.low_quality = True
    if bio.n_valid == 0:
        cd.low_quality = True
        cd.add_note("CONFIRMED: biometría sin tomas válidas — el equipo no da AL, ACD, LT ni CCT promedio")
    if not bio.lens_found:
        cd.add_note(
            "CONFIRMED: sin cristalino en la mayoría de las tomas (LIO o afaquia) — no se mandan ACD ni LT, ni la AL "
            "de las tomas: el tipo de ojo no está en el .opt y el equipo corrige la AL de un pseudofáquico"
        )

    def f(v, nd=3):
        return "—" if v is None else f"{v:.{nd}f}"

    cd.add_note(
        f"CONFIRMED: biometría por toma ({bio.n_valid} válidas de {len(bio.takes)}) — ACD {f(bio.acd_mm)}±{f(bio.acd_sd_mm)} mm, "
        f"LT {f(bio.lt_mm)}±{f(bio.lt_sd_mm)} mm, SD AL {f(bio.al_sd_mm)} mm, SD CCT {f(bio.cct_sd_um, 1)} µm, "
        f"SQI retina mín {f(bio.retina_sqi_min)} "
        "(calibrado con 8 ojos fáquicos de 6 pacientes, 2026)"
    )
    if bio.pupil_mm is not None:
        cd.add_note(
            f"ASSUMED: pupila {f(bio.pupil_mm, 2)} mm — escala deducida 0.0986 mm/px; si el operador la editó en el "
            "equipo, el valor editado no está en el .opt"
        )


def is_anterior_wide(params: dict) -> bool:
    """True si un escaneo ancho de pocas posiciones tiene resolución axial y ancho de segmento anterior."""
    axial = params.get("axial_um")
    width = params.get("scan_width_mm")
    return bool(axial and width and axial >= _ANTERIOR_AXIAL_UM_MIN and width <= _ANTERIOR_MAX_WIDTH_MM)


def _map_study_type(raw_type: str) -> str:
    key = raw_type.upper().replace(" ", "_").replace("-", "_")
    return _TYPE_MAP.get(key, raw_type.lower())


# ── NOEL ID cross-reference index ────────────────────────────────────────────
# Scans sibling .OPT filenames to build {patient_name → noel_id} lookup.
# This resolves NOEL IDs for files without the prefix, as long as at least
# one file for the same patient has it (e.g. fundus exports often do).


def build_noel_index(folder: str | Path, include_processed: bool = False) -> dict[str, str]:
    """Builds a {patient_name → noel_id} lookup from all .OPT filenames in folder.

    Scans recursively, extracts NOEL prefix where present, and maps the
    patient name (apellidos_nombres) to the NOEL ID. Files without prefix
    are skipped — they become consumers of this index, not contributors.

    Args:
        folder: directory to scan (recursive).
        include_processed: if True, also scan processed/ subdirectories.

    Returns:
        dict mapping normalized patient names to NOEL IDs.
    """
    folder = Path(folder)
    index: dict[str, str] = {}

    for opt_file in folder.rglob("*.opt"):
        if not include_processed and "processed" in opt_file.parts:
            continue
        parsed = _parse_revo_filename(opt_file.name)
        if not parsed or not parsed["noel"]:
            continue
        # Files with NOEL prefix but no patient name (e.g. NEDI20160622_20260409_OD_FUNDUS)
        # can't contribute to the name→noel mapping — skip silently
        if not parsed["apellidos"] and not parsed["nombres"]:
            continue
        # Normalize name: "JAURRIETA HINOJOS_JESUS NOEL" → uppercase key
        name_key = f"{parsed['apellidos']}_{parsed['nombres']}".upper()
        if name_key not in index:
            index[name_key] = parsed["noel"]
            logger.debug("NOEL index: %s -> %s", name_key, parsed["noel"])

    logger.info("NOEL index: %d pacientes con NOEL ID en %s", len(index), folder)
    return index


def _parse_revo_filename(fname: str) -> dict | None:
    """Parsea el filename del Revo FC130 de forma robusta.

    Maneja dos órdenes de los campos finales:
      ..._LAT_TYPE.opt   (archivos sin NOEL prefix)
      ..._TYPE_LAT.opt   (archivos con NOEL prefix, donde TYPE puede tener '_')
    """
    stem = fname
    if stem.lower().endswith(".opt"):
        stem = stem[:-4]

    # Detectar NOEL prefix
    noel_id = ""
    m = _NOEL_PREFIX.match(stem)
    if m and is_valid_noel(m.group(1)):
        noel_id = m.group(1).upper()
        stem = m.group(2)

    # Separar por '_' y encontrar fecha (8 dígitos) y hora (6 dígitos)
    parts = stem.split("_")
    # Copia con sello de hora al final (`..._OD_OPTIC_NERVE_20261211_101427`): el sello no es la fecha
    # ni la hora del estudio. Se quita cuando hay otra fecha antes.
    if (
        len(parts) >= 4
        and _DATE_RE.fullmatch(parts[-2])
        and _TIME_RE.fullmatch(parts[-1])
        and any(_DATE_RE.fullmatch(x) for x in parts[:-2])
    ):
        parts = parts[:-2]
    date_idx = time_idx = -1
    for i, p in enumerate(parts):
        if _DATE_RE.fullmatch(p) and date_idx == -1:
            date_idx = i
        elif _TIME_RE.fullmatch(p) and date_idx != -1 and time_idx == -1:
            time_idx = i

    if date_idx == -1:
        return None  # no es un filename Revo reconocible

    if time_idx == -1:
        # No time field — e.g. "SILT20160101_20260409_OD_FUNDUS" or
        # "SILT19630101_SYNTHETIC_PATIENT_20260409_OD_FUNDUS" (NOEL + [name] + date + lat + type).
        # Sin NOEL solo se acepta si tras la fecha hay un ojo (OD/OS): "APELLIDO_NOMBRE_20261210_OD_OPTIC_NERVE".
        if not noel_id and not any(_LAT_RE.fullmatch(x) for x in parts[date_idx + 1 :]):
            return None
        date = parts[date_idx]
        # Extract patient name from parts before date (if any)
        if date_idx >= 2:
            apellidos = "_".join(parts[: date_idx - 1])
            nombres = parts[date_idx - 1]
        elif date_idx == 1:
            apellidos = ""
            nombres = parts[0]
        else:
            apellidos = ""
            nombres = ""
        if not apellidos and not nombres:
            logger.warning("Filename sin hora ni nombre de paciente (solo NOEL+fecha): %s", fname)
        suffix_parts = parts[date_idx + 1 :]
        lat = ""
        raw_type = ""
        if suffix_parts:
            lat_indices = [i for i, p in enumerate(suffix_parts) if _LAT_RE.fullmatch(p)]
            if lat_indices:
                lat_idx = lat_indices[0]
                lat = _LAT_MAP.get(suffix_parts[lat_idx].upper(), suffix_parts[lat_idx])
                type_parts = [p for i, p in enumerate(suffix_parts) if i != lat_idx]
                while type_parts and (_DATE_RE.fullmatch(type_parts[-1]) or _TIME_RE.fullmatch(type_parts[-1])):
                    type_parts.pop()
                raw_type = "_".join(type_parts)
        return {
            "noel": noel_id,
            "apellidos": apellidos,
            "nombres": nombres,
            "date": date,
            "time": "",
            "lat": lat,
            "type": raw_type,
        }

    date = parts[date_idx]
    time = parts[time_idx]

    # Reconstruir apellidos/nombres: todo lo que hay entre (noel stripped) y fecha
    apellidos = "_".join(parts[: date_idx - 1])
    nombres = parts[date_idx - 1] if date_idx > 0 else ""

    # Los campos después de time son: LAT + TYPE o TYPE + LAT
    suffix_parts = parts[time_idx + 1 :]

    lat = ""
    raw_type = ""

    if not suffix_parts:
        return None

    # Estrategia: encontrar el token que sea OD/OS, el resto es tipo
    lat_indices = [i for i, p in enumerate(suffix_parts) if _LAT_RE.fullmatch(p)]
    if not lat_indices:
        return None

    lat_idx = lat_indices[0]
    lat = _LAT_MAP.get(suffix_parts[lat_idx].upper(), suffix_parts[lat_idx])
    type_parts = [p for i, p in enumerate(suffix_parts) if i != lat_idx]
    # Descartar timestamps de copia appended al final (ej. _20260402_011510)
    while type_parts and (_DATE_RE.fullmatch(type_parts[-1]) or _TIME_RE.fullmatch(type_parts[-1])):
        type_parts.pop()
    raw_type = "_".join(type_parts)

    return {
        "noel": noel_id,
        "apellidos": apellidos,
        "nombres": nombres,
        "date": date,
        "time": time,
        "lat": lat,
        "type": raw_type,
    }


# ── Parsing binario del contenedor .opt ─────────────────────────────────────


def _read_top_chunks(filepath: Path, max_bytes: int = 800_000) -> dict[str, bytes]:
    """Lee los chunks top-level del archivo .opt."""
    chunks: dict[str, bytes] = {}
    with open(filepath, "rb") as fh:
        data = fh.read(max_bytes)

    pos = 0
    while pos <= len(data) - 16:
        if data[pos : pos + 4] not in _ALL_MAGIC:
            pos += 1
            continue
        start = pos
        pos += 4
        name_len = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if name_len == 0 or name_len > 64:
            pos = start + 1
            continue
        name = data[pos : pos + name_len].decode("ascii", errors="replace").rstrip("\x00")
        pos += name_len
        if pos < len(data) and data[pos] == 0:
            pos += 1
        pos += 4  # checksum
        if pos + 8 > len(data):
            break
        sz1, _ = struct.unpack_from("<II", data, pos)
        pos += 8
        if pos + sz1 > len(data):
            break
        chunks[name] = data[pos : pos + sz1]
        pos += sz1

    return chunks


def _decompress_params(raw: bytes) -> bytes | None:
    """Intenta descomprimir el contenido de PARAMS.DAT con zlib."""
    # Buscar el sub-chunk PARAMS y descomprimir
    pos = 0
    while pos <= len(raw) - 16:
        if raw[pos : pos + 4] not in _ALL_MAGIC:
            pos += 1
            continue
        start = pos
        pos += 4
        name_len = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        if name_len == 0 or name_len > 64:
            pos = start + 1
            continue
        name = raw[pos : pos + name_len].decode("ascii", errors="replace").rstrip("\x00")
        pos += name_len
        if pos < len(raw) and raw[pos] == 0:
            pos += 1
        pos += 4
        if pos + 8 > len(raw):
            break
        sz1, _ = struct.unpack_from("<II", raw, pos)
        pos += 8
        sub_data = raw[pos : pos + sz1]
        pos += sz1

        if name in ("PARAMS", "OCTPARAMS"):
            # El primer byte puede ser 00 (padding), luego el header zlib 78 xx
            for offset in range(min(4, len(sub_data))):
                candidate = sub_data[offset:]
                if len(candidate) > 2 and candidate[0] == 0x78:
                    try:
                        return zlib.decompress(candidate)
                    except zlib.error:
                        continue
    return None


def _extract_floats_near_strings(decompressed: bytes) -> dict[str, float]:
    """Busca floats float32 cerca de strings conocidos en datos descomprimidos."""
    results: dict[str, float] = {}
    keywords = {
        b"width": "width_mm",
        b"height": "height_mm",
        b"depth": "depth_mm",
        b"scale": "scale",
        b"pixel": "pixel_size",
    }
    for kw, label in keywords.items():
        idx = decompressed.lower().find(kw)
        if idx != -1:
            # Buscar float32 en los 20 bytes siguientes
            for off in range(idx, min(idx + 20, len(decompressed) - 4)):
                val = struct.unpack_from("<f", decompressed, off)[0]
                if 0.001 < abs(val) < 100.0:
                    results[label] = round(val, 4)
                    break
    return results


# ── API pública ─────────────────────────────────────────────────────────────


def extract_from_opt(
    filepath: str | Path,
    noel_index: dict[str, str] | None = None,
) -> OCTClinicalData:
    """Extrae OCTClinicalData de un archivo .opt del Revo FC130.

    Args:
        filepath:   ruta al archivo .opt (solo lectura).
        noel_index: {patient_name → noel_id} lookup from build_noel_index().
                    If provided, resolves NOEL ID for files without prefix.

    Returns:
        OCTClinicalData con campos anotados por nivel de confianza.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(filepath)

    cd = OCTClinicalData(source_file=str(filepath))

    # ── Nivel 1: CONFIRMED — filename ───────────────────────────────────────
    fname = filepath.name
    g = _parse_revo_filename(fname)

    if g:
        cd.laterality = g["lat"]
        cd.study_date = g["date"]
        cd.study_time = g["time"]
        cd.study_type = _map_study_type(g["type"])
        cd.patient_name = f"{g['apellidos']}_{g['nombres']}" if g["apellidos"] else g["nombres"]
        cd.add_note("CONFIRMED: laterality, study_date, study_time, study_type, patient_name — desde filename")

        if g["noel"]:
            cd.noel_id = g["noel"]
            cd.add_note("CONFIRMED: noel_id — presente en filename como prefijo")
        elif noel_index:
            name_key = f"{g['apellidos']}_{g['nombres']}".upper()
            resolved = noel_index.get(name_key)
            if resolved:
                cd.noel_id = resolved
                cd.extraction_confidence = "assumed"
                cd.add_note(f"ASSUMED: noel_id={resolved} — resuelto via cross-reference de archivos hermanos")
            else:
                cd.add_note("UNKNOWN: noel_id — no en filename ni en cross-reference")
        else:
            cd.add_note("UNKNOWN: noel_id — no en filename y sin DOB para construirlo")

        logger.info(
            "Filename parseado: %s | lat=%s type=%s date=%s noel=%s",
            fname,
            cd.laterality,
            cd.study_type,
            cd.study_date,
            cd.noel_id or "(none)",
        )
    else:
        cd.add_note("UNKNOWN: filename no coincide con patrón Revo FC130 esperado")
        logger.warning("Filename no parseado: %s", fname)

    # Hora real de la toma: el StudyInstanceUID sólo trae la de la visita
    if cd.study_date:
        try:
            from transducin.revo_opt_reader import extract_acquisition_time, parse_opt_chunks

            _raw = filepath.read_bytes()
            cd.acquisition_time = extract_acquisition_time(_raw, parse_opt_chunks(_raw), cd.study_date)
        except (OSError, ValueError) as e:
            logger.warning("Hora de la toma no disponible: %s", e)
        if cd.acquisition_time:
            cd.add_note("CONFIRMED: acquisition_time — SOCT.db por el GUID del examen")

    # ── Nivel 0: keyword matching en filename stem ─────────────────────────────
    # Corre antes de chunk inference: keywords explícitos en el stem del archivo
    # (biometria, topografia, calculo_lio) tienen precedencia sobre la detección
    # genérica por chunks/dimensiones.
    if not cd.study_type:
        _stem_lower = filepath.stem.lower()
        for _kw, _ktype in _FILENAME_KEYWORDS.items():
            if _kw in _stem_lower:
                cd.study_type = _ktype
                cd.add_note(f"ASSUMED: study_type={_ktype} — keyword '{_kw}' en filename stem")
                logger.info("study_type inferido de keyword '%s': %s", _kw, _ktype)
                break

    # ── Nivel 1.5 / 1.6: laterality y study_type desde chunks ──────────────────
    # Single file-read pass handles both inferences when filename gives neither.
    # _need_dmarkers: override macular→optic_nerve when DMARKERS chunk is present,
    # even when filename already gave study_type="macular". Validated: site-B corpus
    # v11.5.x exports disc scans as _OCT (→ "macular") but includes DMARKERS chunk.
    _need_lat = not cd.laterality
    _need_type = not cd.study_type
    _need_dmarkers = cd.study_type == "macular"
    if _need_lat or _need_type or _need_dmarkers:
        try:
            from transducin.revo_opt_reader import parse_octparams, parse_opt_chunks

            _raw = filepath.read_bytes()
            _chunks = parse_opt_chunks(_raw)
            _params = parse_octparams(_raw, _chunks)

            if _need_lat:
                # Tag 23 = posición horizontal del fóvea/disco en mm.
                # Positivo → OS (L), negativo → OD (R).
                # Validado contra 13/13 archivos REVO60 con ground truth de filename.
                _x = _params.get("scan_center_x_mm")
                if _x is not None and _x != 0.0:
                    cd.laterality = "L" if _x > 0 else "R"
                    cd.add_note(
                        f"ASSUMED: laterality={cd.laterality} — OCTPARAMS tag 23 "
                        f"scan_center_x_mm={_x:.4f} mm (positivo=OS, negativo=OD)"
                    )
                    logger.info(
                        "Lateralidad inferida de OCTPARAMS tag 23: %s (x=%.4f mm)",
                        cd.laterality,
                        _x,
                    )

            if _need_type:
                # Precedencia: ANGPRV > DMARKERS > EYE+n_frames > FNDSRECO-sin-EYE.
                # DMARKERS = marcadores de disco → optic_nerve en REVO60 y REVO130,
                # validado contra 21.1.2 (OS/OD) y QRO REVO130 (191fr); ausente en macular.
                # EYE+n<100 es fallback para cubos ONH sin DMARKERS (ej. scans legacy).
                _n = _params.get("n_bscans") or 0
                if "ANGPRV" in _chunks:
                    _inferred = "angio"
                elif "DMARKERS" in _chunks:
                    _inferred = "optic_nerve"
                elif "EYE" in _chunks:
                    _inferred = "macular" if _n >= 100 else "optic_nerve"
                elif "FNDSRECO" in _chunks:
                    _inferred = "widefield"
                else:
                    _inferred = ""
                if _inferred:
                    cd.study_type = _inferred
                    cd.add_note(
                        f"ASSUMED: study_type={_inferred} — inferido de chunks "
                        f"(ANGPRV={'ANGPRV' in _chunks}, DMARKERS={'DMARKERS' in _chunks}, "
                        f"EYE={'EYE' in _chunks}, FNDSRECO={'FNDSRECO' in _chunks}, n_bscans={_n})"
                    )
                    logger.info(
                        "study_type inferido de chunks: %s (ANGPRV=%s, DMARKERS=%s, EYE=%s, FNDSRECO=%s, n=%d)",
                        _inferred,
                        "ANGPRV" in _chunks,
                        "DMARKERS" in _chunks,
                        "EYE" in _chunks,
                        "FNDSRECO" in _chunks,
                        _n,
                    )
            elif _need_dmarkers and "ANGPRV" in _chunks:
                # OCT-A files exported as _OCT (→ "macular") but with ANGPRV chunk.
                cd.study_type = "angio"
                cd.add_note("CONFIRMED: study_type overridden macular→angio — ANGPRV chunk present")
                logger.info("study_type overridden macular→angio — ANGPRV chunk present")
            elif _need_dmarkers and "DMARKERS" in _chunks:
                # Override macular→optic_nerve only when dimensions are NOT a known
                # macular pattern. SOCT ≥21.5.0 adds a stub DMARKERS chunk to macular
                # cubes (256×768 FC130; 85×640 REVO60) — these must not be overridden.
                _na = _params.get("n_ascans") or 0
                _known_macular_dims = (
                    (_n in (168, 256) and _na in (768, 1024))  # FC130 macular
                    or (_n == 85 and _na == 640)  # REVO60 macular
                )
                if not _known_macular_dims:
                    cd.study_type = "optic_nerve"
                    cd.add_note(
                        "CONFIRMED: study_type overridden macular→optic_nerve — "
                        f"DMARKERS chunk present and dims {_n}fr×{_na}px not a known macular pattern"
                    )
                    logger.info(
                        "study_type overridden macular→optic_nerve — DMARKERS present, dims %dfr×%dpx",
                        _n,
                        _na,
                    )
        except Exception as e:
            logger.debug("Inferencia de lateralidad/study_type desde chunks fallida: %s", e)

    # ── Nivel 2: CONFIRMED — segmentación via revo_opt_reader ──────────────────
    # Detección de tipo por dimensiones: anula el tipo del filename si las
    # dimensiones indican un tipo distinto (ej. _OCT puede ser macular u ONH).
    if cd.study_type in ("macular", "rnfl", "oct", "optic_nerve", "angio", "hd_line", "wide_field", "wide_3d"):
        try:
            from transducin.revo_opt_reader import (
                compute_etdrs,
                compute_peripapillary_rnfl,
                extract_disc_center,
                extract_layer,
                parse_octparams,
                parse_opt_chunks,
            )

            raw_bytes = filepath.read_bytes()
            chunks = parse_opt_chunks(raw_bytes)
            params = parse_octparams(raw_bytes, chunks)

            n_frames = params.get("n_bscans")
            n_ascans = params.get("n_ascans")

            # Clasificación por dimensiones — valores verificados contra archivos reales.
            # n_bscans en OCTPARAMS = posiciones de escaneo (no T-chunks reales;
            # T-chunks = n_bscans × n_averages).
            #
            # FC130 ONH:       192 × 640              → optic_nerve
            # REVO60 ONH:      112 × 512              → optic_nerve
            # FC130 macular:   168 × 1024 (v21.1.2)   → macular
            #                  256 × 768  (v21.5.0)   → macular
            # REVO60 macular:   85 × 640              → macular
            # ANGIO:           319-320 × ≤320         → angio
            # ultra_wide:      n_ascans ≥ 4096        → ultra_wide
            # wide_field:      n_bscans ≤ 8, ≥ 1024   → wide_field
            # hd_line:         n_bscans ≤ 25, ≥ 512   → hd_line
            if n_frames is not None and n_ascans is not None:
                if n_frames == 192 and n_ascans == 640:
                    new_type = "optic_nerve"  # FC130 ONH
                elif n_frames == 112 and n_ascans == 512:
                    new_type = "optic_nerve"  # REVO60 ONH
                elif n_frames in (168, 256) and n_ascans in (768, 1024):
                    new_type = "macular"  # FC130 macular (v21.1.2: 168×1024; v21.5.0: 256×768)
                elif n_frames == 85 and n_ascans == 640:
                    new_type = "macular"  # REVO60 macular
                elif n_frames in (304, 319, 320) and n_ascans <= 320:
                    new_type = "angio"  # REVO60 OCTA: 304×304; FC130 OCTA: 319/320×320
                elif n_frames <= 8 and n_ascans >= 1024 and is_anterior_wide(params):
                    new_type = "anterior"
                elif is_anterior_volume(params):
                    # topografía / segmento anterior: nunca SR macular. Va antes de ultra_wide: el «anterior wide»
                    # de 6×8192 a 16 mm y 3.724 µm/px salía ultra_wide (comparado con el reporte del Revo, 26-feb-2026)
                    new_type = "anterior"
                elif n_ascans >= 4096:
                    new_type = "ultra_wide"
                elif n_frames <= 8 and n_ascans >= 1024:
                    new_type = "wide_field"
                elif n_frames <= 25 and n_ascans >= 512:
                    new_type = "hd_line"
                else:
                    new_type = None

                # Revo «Widefield 3D / Photo» (12 mm, 768×256): cubo ancho con mácula y disco. El nombre del
                # archivo lo rotula OPTIC_NERVE u OCT (hallazgo 10-dic-2026, 12/12 OPTIC_NERVE de ese tamaño), así
                # que mandan las dimensiones y el ancho. El reporte del equipo da ETDRS y medidas de disco.
                if (n_frames, n_ascans) == (256, 768) and (params.get("scan_width_mm") or 0) >= _WIDE_3D_MIN_WIDTH_MM:
                    new_type = "wide_3d"

                if new_type is not None and cd.study_type != new_type:
                    old_type = cd.study_type
                    cd.study_type = new_type
                    cd.add_note(
                        f"CONFIRMED: study_type={new_type} — detectado por dimensiones "
                        f"{n_frames}fr × {n_ascans}px (reclasificado desde {old_type!r})"
                    )
                    logger.info(
                        "Tipo reclasificado %r → %r por dimensiones %dfr × %dpx",
                        old_type,
                        new_type,
                        n_frames,
                        n_ascans,
                    )
        except Exception as e:
            logger.warning("Detección de dimensiones fallida para %s: %s", filepath.name, e)

    if cd.study_type in ("macular", "rnfl", "oct", "wide_3d"):
        try:
            from transducin.revo_opt_reader import compute_etdrs, read_opt

            result = read_opt(filepath)

            # CMT
            cmt = result.get("cmt_um")
            if cmt is not None:
                cd.cmt_um = cmt
                cd.add_note(
                    f"CONFIRMED: cmt_um={cmt:.1f} µm — mean(BM-TOP/ILM) central 1mm, axial {result['params']['axial_um']:.3f} µm/px"
                )
                logger.info("CMT calculado: %.1f µm", cmt)
            else:
                reason = result.get("cmt_failure_reason") or "bottom_zero"
                cd.cmt_failure_reason = reason
                cd.add_note(f"UNKNOWN: cmt_um ausente — razón={reason}")

            # SQI (Signal Quality Index)
            sqi = result.get("sqi")
            if sqi is not None and len(sqi) > 0:
                cd.sqi_mean = float(sqi.mean())
                n_bad = int((sqi < 0.5).sum())
                cd.add_note(
                    f"CONFIRMED: sqi_mean={cd.sqi_mean:.3f} (n={len(sqi)} B-scans, {n_bad} excluídos por SQI<0.5)"
                )
                logger.info("SQI: mean=%.3f, %d B-scans excluídos", cd.sqi_mean, n_bad)

            # Re-calcular ETDRS, RNFL y mGCIPL con lateralidad correcta
            fovea = result.get("fovea")
            fovea_center = (fovea["b"], fovea["a"]) if fovea else None
            if fovea and "disc_dist_mm" in fovea:
                cd.add_note(
                    f"ESTIMATED: fóvea estimada por geometría (profundidad {fovea['depth_um']:.0f} µm, "
                    f"a {fovea['disc_dist_mm']:.1f} mm del disco); escaneo ancho, centro del volumen != fóvea"
                )
            elif fovea:
                cd.add_note(
                    f"ESTIMATED: foseta estimada por el mínimo de espesor suavizado (contraste {fovea['depth_um']:.0f} µm); "
                    "la medición se centra en ella y no en el centro del volumen (ADR-033)"
                )
            if result.get("cmt_failure_reason") == "fovea_not_centered":
                cd.add_note("ASSUMED: ETDRS/RNFL/mGCIPL omitidos — escaneo ancho con disco sin fóvea localizable")
            elif cd.laterality:
                from transducin.revo_opt_reader import (
                    compute_etdrs,
                    extract_layer,
                    parse_octparams,
                    parse_opt_chunks,
                )

                raw = filepath.read_bytes()
                chunks = parse_opt_chunks(raw)
                params = parse_octparams(raw, chunks)
                top = extract_layer(raw, chunks, "TOP")  # ILM = superficie retinal
                nfl = extract_layer(raw, chunks, "NFL")
                bm = extract_layer(raw, chunks, "BM")
                lat = cd.laterality
                # Orientación validada de Revo (ADR-033); sin ella las funciones aplican la regla heredada.
                from transducin.etdrs import REVO_VALIDATED

                # ETDRS = grosor retinal completo (BM − TOP/ILM)
                etdrs = compute_etdrs(top, bm, params, laterality=lat, center=fovea_center, orientation=REVO_VALIDATED)
                if etdrs is not None and etdrs.has_data():
                    cd.etdrs_grid = etdrs
                    cd.add_note(
                        f"CONFIRMED: etdrs_grid C={etdrs.C:.1f} S1={etdrs.S1:.1f} "
                        f"N1={etdrs.N1:.1f} I1={etdrs.I1:.1f} T1={etdrs.T1:.1f} µm"
                    )
                    logger.info(
                        "ETDRS: C=%.1f S1=%.1f N1=%.1f I1=%.1f T1=%.1f µm",
                        etdrs.C,
                        etdrs.S1,
                        etdrs.N1,
                        etdrs.I1,
                        etdrs.T1,
                    )

                # Otras capas del Revo en la rejilla ETDRS (mapas «Espesor retinal interno/externo» y «MZ/EZ-RPE»);
                # validado con el equipo en 2 ojos (26-feb-2026): ≤ 3 µm por sector.
                inl = extract_layer(raw, chunks, "INL")
                onl = extract_layer(raw, chunks, "ONL")
                for attr, inner, outer in (
                    ("inner_retina_grid", top, inl),
                    ("outer_retina_grid", inl, bm),
                    ("ezrpe_grid", onl, bm),
                ):
                    layer_grid = compute_etdrs(
                        inner, outer, params, laterality=lat, center=fovea_center, orientation=REVO_VALIDATED
                    )
                    if layer_grid is not None and layer_grid.has_data():
                        setattr(cd, attr, layer_grid)

                # Vista «Ganglionar» del Revo: anillo elíptico 0.5×0.6–2.0×2.4 mm, 6 sectores, promedio y mínimo.
                # Contornos: NFL = borde NFL/GCL, IPL = borde IPL/INL. Hasta dic-2026 se usaban GCL − NFL e INL − GCL
                # (otras capas) en un círculo de 1–6 mm; validado contra el equipo en 2 ojos (26-feb-2026).
                from transducin.revo_opt_reader import compute_ganglion_grid

                ipl = extract_layer(raw, chunks, "IPL")
                for attr, inner, outer, name in (
                    ("mrnfl_grid", top, nfl, "mRNFL"),
                    ("gcipl_grid", nfl, ipl, "mGCIPL"),
                    ("gcc_grid", top, ipl, "GCC"),
                ):
                    grid = compute_ganglion_grid(inner, outer, params, lat, center=fovea_center)
                    if grid is not None and grid.has_data():
                        setattr(cd, attr, grid)
                        cd.add_note(
                            f"CONFIRMED: {name} (rejilla ganglionar Revo) prom={grid.average:.1f} mín={grid.minimum:.1f} µm"
                        )
                if cd.gcipl_grid is not None:
                    cd.gcl_avg_um = cd.gcipl_grid.average
            else:
                cd.add_note("ASSUMED: ETDRS/RNFL/mGCIPL no calculable — lateralidad desconocida")
        except Exception as e:
            cd.add_note(f"ASSUMED: CMT/ETDRS no calculable — {e}")
            logger.warning("CMT/ETDRS no calculable para %s: %s", filepath.name, e)
    if cd.study_type in ("optic_nerve", "wide_3d"):
        # RNFL peripapillar y disco óptico
        try:
            from transducin.revo_opt_reader import (
                compute_disc_metrics,
                compute_peripapillary_rnfl,
                extract_disc_center,
                extract_layer,
                parse_octparams,
                parse_opt_chunks,
            )

            raw_bytes = filepath.read_bytes()
            chunks = parse_opt_chunks(raw_bytes)
            params = parse_octparams(raw_bytes, chunks)
            nfl = extract_layer(raw_bytes, chunks, "NFL")
            top = extract_layer(raw_bytes, chunks, "TOP")
            lat = cd.laterality or "R"

            # Compuerta de calidad (hallazgo 10-dic-2026): con señal mala o sin disco marcado, el RNFL y la
            # copa salen inventados (C/D 0.01 con RNFL 46 µm en cubos con 100 % de cortes SQI < 0.5).
            from transducin.revo_opt_reader import extract_sqi, scan_includes_disc

            sqi = extract_sqi(raw_bytes, chunks)
            if sqi is not None and len(sqi) > 0:
                cd.sqi_mean = float(sqi.mean())
                cd.qi = estimate_qi(cd.sqi_mean)
                cd.add_note(f"ASSUMED: QI estimado {cd.qi} (del SQI medio {cd.sqi_mean:.3f})")
            reason = disc_quality_problem(sqi, scan_includes_disc(raw_bytes, chunks))
            if reason == "low_signal_quality":
                # Decisión del titular (2026-12-14): se miden igual, como hace el reporte del Revo («QI: NG»),
                # y el SR las marca como calidad subóptima para que el visor no las use en la progresión.
                cd.low_quality = True
                cd.add_note("ASSUMED: calidad de señal baja (equivale a QI NG del Revo) — medidas marcadas")
                reason = ""
            if reason:
                cd.add_note(f"ASSUMED: RNFL y medidas de disco omitidas — {reason}")
                logger.info("Disco sin medir (%s): %s", reason, filepath.name)
                raise _DiscNotMeasured(reason)

            b_center, a_center = extract_disc_center(raw_bytes, chunks, params)
            logger.info("Centro disco: B=%.1f A=%.1f", b_center, a_center)

            prnfl = compute_peripapillary_rnfl(
                nfl,
                top,
                params,
                laterality=lat,
                b_center=b_center,
                a_center=a_center,
            )
            _sectors = (prnfl.global_avg, prnfl.superior, prnfl.inferior, prnfl.nasal, prnfl.temporal) if prnfl else ()
            if prnfl is not None and prnfl.has_data() and any(v is None for v in _sectors):
                # El anillo de 3.4 mm se sale del volumen (disco cerca del borde de un cubo ancho): un sector queda
                # vacío y el global saldría sesgado. No se da RNFL; el C/D se calcula igual.
                cd.add_note("ASSUMED: RNFL peripapillar omitido — el anillo de 3.4 mm sale del volumen (sector vacío)")
                logger.info("RNFL peripapillar omitido: anillo fuera del volumen en %s", filepath.name)
            elif prnfl is not None and prnfl.has_data():
                cd.rnfl = prnfl
                cd.add_note(
                    f"CONFIRMED: RNFL peripapillar (3.4mm ring) "
                    f"global={prnfl.global_avg:.1f} "
                    f"S={prnfl.superior:.1f} N={prnfl.nasal:.1f} "
                    f"I={prnfl.inferior:.1f} T={prnfl.temporal:.1f} µm"
                )
                logger.info(
                    "RNFL peripapillar: global=%.1f S=%.1f N=%.1f I=%.1f T=%.1f µm",
                    prnfl.global_avg,
                    prnfl.superior,
                    prnfl.nasal,
                    prnfl.inferior,
                    prnfl.temporal,
                )
            else:
                cd.add_note("ASSUMED: RNFL peripapillar no calculable — capas TOP/NFL ausentes o inválidas")

            # Métricas de disco: plano de las puntas de DMARKERS + 150 µm (ADR-034)
            disc = compute_disc_metrics(top, raw_bytes, chunks, params)
            if disc:
                cd.cup_disc_ratio = disc["cdr"]  # razón de áreas copa/disco
                cd.vcdr = disc["vcdr"]
                cd.hcdr = disc["hcdr"]
                cd.disc_area_mm2 = disc["disc_area_mm2"]
                cd.cup_area_mm2 = disc["cup_area_mm2"]
                cd.rim_area_mm2 = disc["rim_area_mm2"]
                cd.cup_vol_mm3 = disc["cup_vol_mm3"]
                cd.cup_depth_mean_mm = disc["cup_depth_mean_mm"]
                cd.cup_depth_max_mm = disc["cup_depth_max_mm"]
                cd.disc_diam_h_mm = disc["disc_diam_h_mm"]
                cd.disc_diam_v_mm = disc["disc_diam_v_mm"]
                cd.cup_diam_h_mm = disc["cup_diam_h_mm"]
                cd.cup_diam_v_mm = disc["cup_diam_v_mm"]
                cd.cup_method = disc["cup_method"]
                for k in ("rim_vol_mm3", "rim_disc_min", "ddls", "cup_vh_ratio"):
                    setattr(cd, k, disc[k])
                level = "CONFIRMED" if disc["cup_method"] == "dmarkers_plane" else "ASSUMED"
                cd.add_note(
                    f"{level}: disco ({disc['cup_method']}) C/D áreas={disc['cdr']:.3f} "
                    f"V={disc['vcdr']:.3f} H={disc['hcdr']:.3f} "
                    f"disco={disc['disc_area_mm2']:.3f}mm² copa={disc['cup_area_mm2']:.3f}mm² "
                    f"borde={disc['rim_area_mm2']:.3f}mm² vol copa={disc['cup_vol_mm3']:.4f}mm³"
                )
                logger.info(
                    "Disco (%s): C/D áreas=%.3f V=%.3f H=%.3f disco=%.3fmm² borde=%.3fmm²",
                    disc["cup_method"],
                    disc["cdr"],
                    disc["vcdr"],
                    disc["hcdr"],
                    disc["disc_area_mm2"],
                    disc["rim_area_mm2"],
                )
            else:
                cd.add_note("ASSUMED: disco no calculable — DMARKERS ausente o ILM inválida")

        except _DiscNotMeasured:
            pass  # motivo ya anotado; el SR queda sin medidas de disco y no se sube
        except Exception as e:
            cd.add_note(f"ASSUMED: RNFL peripapillar/C/D no calculable — {e}")
            logger.warning("RNFL peripapillar/C/D no calculable para %s: %s", filepath.name, e)

    if cd.study_type == "angio":
        # AngioOCT: registrar dimensiones, preview ANGPRV y SQI si disponible
        try:
            from transducin.revo_opt_reader import (
                decode_i8_image,
                extract_sqi,
                parse_octparams,
                parse_opt_chunks,
            )

            raw_bytes = filepath.read_bytes()
            chunks = parse_opt_chunks(raw_bytes)
            params = parse_octparams(raw_bytes, chunks)
            angprv = decode_i8_image(raw_bytes, chunks, "ANGPRV")
            n_fr = params.get("n_bscans")
            n_asc = params.get("n_ascans")
            if angprv is not None:
                cd.add_note(
                    f"CONFIRMED: ANGIO scan {n_fr}fr × {n_asc}px — "
                    f"ANGPRV en-face preview {angprv.shape[1]}×{angprv.shape[0]} px disponible"
                )
                logger.info("ANGIO: ANGPRV %dx%d extraído", angprv.shape[1], angprv.shape[0])
            else:
                cd.add_note(f"ASSUMED: ANGIO scan {n_fr}fr × {n_asc}px — sin ANGPRV")
            # SQI del cubo OCTA (si el equipo lo registró)
            sqi = extract_sqi(raw_bytes, chunks)
            if sqi is not None and len(sqi) > 0:
                cd.sqi_mean = float(sqi.mean())
                cd.add_note(f"CONFIRMED: sqi_mean={cd.sqi_mean:.3f} (ANGIO, n={len(sqi)} frames)")
                logger.info("ANGIO SQI: mean=%.3f n=%d", cd.sqi_mean, len(sqi))
        except Exception as e:
            cd.add_note(f"ASSUMED: ANGIO no procesable — {e}")
            logger.warning("ANGIO no procesable para %s: %s", filepath.name, e)

    elif cd.study_type == "biometry":
        # Biometría MYOPI: longitud axial, CCT, queratometría
        try:
            from transducin.revo_opt_reader import read_opt

            result = read_opt(filepath)
            myopi = result.get("myopi")
            if myopi:
                side = "leftOriginalParams" if cd.laterality == "L" else "rightOriginalParams"
                params_bio = myopi.get(side, {}).get("biometry", {})
                al = params_bio.get("al")
                cct = params_bio.get("cct")
                topo = myopi.get(side, {}).get("topo", {})
                k1 = topo.get("k1")
                k2 = topo.get("k2")
                if al is not None:
                    cd.axial_length_mm = float(al)
                    cd.add_note(f"CONFIRMED: axial_length_mm={al:.3f} mm — MYOPI JSON")
                    logger.info("Longitud axial: %.3f mm", al)
                if cct is not None:
                    cd.cct_um = float(cct) * 1000.0  # mm → µm
                    cd.add_note(f"CONFIRMED: cct_um={cd.cct_um:.1f} µm — MYOPI JSON")
                    logger.info("CCT: %.1f µm", cd.cct_um)
                cd.k1_mm = _keratometry_radius_mm(k1)
                cd.k2_mm = _keratometry_radius_mm(k2)
        except Exception as e:
            cd.add_note(f"ASSUMED: biometría no extraíble — {e}")
            logger.warning("Biometría no extraíble para %s: %s", filepath.name, e)

        # Tomas S0…S9 + CEP: ACD, LT, SD y pupila (el .opt trae las tomas del ojo del archivo)
        try:
            from transducin import revo_anterior
            from transducin.revo_opt_reader import parse_opt_chunks

            raw_bytes = filepath.read_bytes()
            bio = revo_anterior.extract_biometry(raw_bytes, parse_opt_chunks(raw_bytes))
            if bio is not None:
                _apply_biometry_takes(cd, bio)
        except Exception as e:
            cd.add_note(f"ASSUMED: tomas de biometría no extraíbles — {e}")
            logger.warning("Tomas de biometría no extraíbles para %s: %s", filepath.name, e)

        # K desde la topografía del mismo ojo y día (el MYOPI del Revo trae las K vacías)
        try:
            _apply_topography_keratometry(cd, filepath)
        except Exception as e:
            cd.add_note(f"ASSUMED: K de topografía no extraíble — {e}")
            logger.warning("K de topografía no extraíble para %s: %s", filepath.name, e)
    elif cd.study_type == "anterior":
        try:
            from transducin import revo_anterior
            from transducin.revo_opt_reader import (
                _extract_layer_with_fallback,
                extract_layer,
                parse_octparams,
                parse_opt_chunks,
            )

            raw_bytes = filepath.read_bytes()
            chunks = parse_opt_chunks(raw_bytes)
            if "TOPOCOREL" in chunks:
                params = parse_octparams(raw_bytes, chunks)
                top = extract_layer(raw_bytes, chunks, "TOP")
                bottom = _extract_layer_with_fallback(raw_bytes, chunks, "BOTTOM", "BM")
                if top is not None and bottom is not None and revo_anterior.topography_meridians(top.shape[0]):
                    topo = revo_anterior.compute_topography(top, bottom, params["axial_um"], params["lateral_um"])
                    cd.topo_km_d = topo.km_d
                    cd.topo_kpost_d = topo.kpost_d
                    cd.topo_cct_um = topo.cct_um
                    cd.topo_tqf = revo_anterior.topography_tqf(raw_bytes, chunks)
                    if cd.topo_tqf is not None and cd.topo_tqf != 1:
                        cd.low_quality = True
                    cd.measurement_provenance = cd.measurement_provenance or "vendor_contour_derived"
                    cd.add_note(
                        f"CONFIRMED: topografía {topo.n_meridians} meridianos — Km {topo.km_d} D, K post {topo.kpost_d} D, "
                        f"CCT {topo.cct_um} µm (escala axial / {revo_anterior.TOPO_CORNEA_INDEX}); TopoTQF={cd.topo_tqf}"
                    )
                else:
                    cd.add_note("ASSUMED: topografía sin contornos TOP/BOTTOM en 16 o más meridianos — sin medidas")
            else:
                cd.add_note("ASSUMED: segmento anterior sin TOPOCOREL — no es topografía, sin medidas")
        except Exception as e:
            cd.add_note(f"ASSUMED: topografía no extraíble — {e}")
            logger.warning("Topografía no extraíble para %s: %s", filepath.name, e)
    elif cd.study_type not in ("macular", "rnfl", "oct", "optic_nerve", "wide_3d"):
        cd.add_note("ASSUMED: estudio no es OCT macular ni biometría — métricas no aplican")

    # ── Nivel 3: UNKNOWN — datos encriptados ─────────────────────────────────
    cd.add_note("UNKNOWN: patient_dob — PATIENT.DAT encriptado")
    if cd.cmt_um is None:
        if cd.cmt_failure_reason is None:
            cd.cmt_failure_reason = "not_macular"
        cd.add_note(f"UNKNOWN: cmt_um — razón={cd.cmt_failure_reason}")

    # Determinar confianza global
    if cd.noel_id and cd.laterality and cd.study_date:
        has_metric = (
            cd.cmt_um is not None or (cd.rnfl is not None and cd.rnfl.has_data()) or cd.axial_length_mm is not None
        )
        cd.extraction_confidence = "confirmed" if has_metric else "assumed"
    else:
        cd.extraction_confidence = "unknown"

    return cd


def extract_batch(folder: str | Path) -> list[OCTClinicalData]:
    """Extrae OCTClinicalData de todos los .opt en una carpeta (recursivo)."""
    folder = Path(folder)
    results = []
    for opt_file in sorted(folder.rglob("*.opt")):
        try:
            cd = extract_from_opt(opt_file)
            results.append(cd)
        except Exception as e:
            logger.error("Error en %s: %s", opt_file.name, e)
    return results


# ─────────────────────────────────────────────────────────────────────────────
# TESTS  —  python transducin/opt_extractor.py
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.WARNING)

    G, R, E = "\033[92m", "\033[91m", "\033[0m"
    errors = 0

    def check(label, got, expected):
        global errors
        ok = got == expected
        print(f"  {'✓' if ok else '✗'} [{G + 'PASS' + E if ok else R + 'FAIL' + E}] {label}")
        if not ok:
            print(f"       got:      {got!r}")
            print(f"       expected: {expected!r}")
            errors += 1

    OPT_DIR = Path("input/REVO/20260309_103910")

    print("\n══ Filename parsing ══")

    # Archivo con NOEL prefix
    with_noel = OPT_DIR / "JAHJ19870831_JAURRIETA HINOJOS_JESUS NOEL_20260226_152342_Color_fundus_OS.opt"
    if with_noel.exists():
        cd = extract_from_opt(with_noel)
        check("noel_id desde filename", cd.noel_id, "JAHJ19870831")
        check("laterality OS→L", cd.laterality, "L")
        check("study_date", cd.study_date, "20260226")
        check("study_type fundus", cd.study_type, "fundus")
        check("confidence ≥ assumed", cd.extraction_confidence in ("assumed", "confirmed"), True)
    else:
        print(f"  ⚠ Archivo no encontrado: {with_noel.name}")

    # Archivo sin NOEL prefix
    no_noel = OPT_DIR / "JAURRIETA HINOJOS_JESUS NOEL_20260226_152342_OS_OCT.opt"
    if no_noel.exists():
        cd2 = extract_from_opt(no_noel)
        check("laterality OS→L (sin noel)", cd2.laterality, "L")
        check("study_date (sin noel)", cd2.study_date, "20260226")
        check("study_type OCT→macular", cd2.study_type, "macular")
        check("patient_name presente", bool(cd2.patient_name), True)
    else:
        print(f"  ⚠ Archivo no encontrado: {no_noel.name}")

    # Biometría
    bmetr = OPT_DIR / "JAURRIETA HINOJOS_JESUS NOEL_20260226_154740_OS_BMETR.opt"
    if bmetr.exists():
        cd3 = extract_from_opt(bmetr)
        check("BMETR → biometry", cd3.study_type, "biometry")
        check("laterality OS→L", cd3.laterality, "L")
    else:
        print(f"  ⚠ Archivo no encontrado: {bmetr.name}")

    print("\n══ DEMO files ══")
    demo = Path("input/REVO/20260309_103910 (1)/DEMO_DEMO_20260226_145352_OD_OCT.opt")
    if demo.exists():
        cd4 = extract_from_opt(demo)
        check("DEMO laterality OD→R", cd4.laterality, "R")
        check("DEMO study_type OCT", cd4.study_type, "macular")
        print(f"  ℹ  confidence: {cd4.extraction_confidence}")
        print("  ℹ  notes:")
        for n in cd4.confidence_notes:
            print(f"       {n}")
    else:
        print(f"  ⚠ Archivo no encontrado: {demo.name}")

    print(f"\n{'══ TODOS LOS TESTS PASARON ══' if errors == 0 else f'══ {errors} FALLARON ══'}\n")
    sys.exit(0 if errors == 0 else 1)
