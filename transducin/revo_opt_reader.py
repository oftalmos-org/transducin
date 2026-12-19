# transducin/revo_opt_reader.py
# SPDX-License-Identifier: Apache-2.0
#
# Reader/converter para archivos .opt del Optopol Revo FC130.
#
# ══════════════════════════════════════════════════════════════════════════════
# MAPA COMPLETO DEL FORMATO .opt — Revo FC130 (Optopol Technology)
# Ingeniería inversa: RetinaOS / oftalmos-org, 2025-2026.
# Este es el primer documento público completo del formato propietario .opt.
# ══════════════════════════════════════════════════════════════════════════════
#
# CONTENEDOR BINARIO
# ──────────────────
# Secuencia de chunks: magic(4) | name_len(4 LE) | name(n bytes) | \x00 |
#                      meta(4) | field2(4) | <datos hasta el próximo magic>
# Magic principal: a5 a5 a5 ff
# Los datos de cada chunk se extienden hasta el siguiente magic o EOF.
# Los chunks individuales se comprimen con zlib:
#   prefijo 1B tipo + 4B LE compressed_size + zlib_stream
#   (algunos usan zlib directo sin prefijo: headers 78 01 / 78 9c / 78 da)
#
# TIPOS DE SCAN Y SUS DIMENSIONES (verificado contra archivos reales)
# ─────────────────────────────────────────────────────────────────────
# IMPORTANTE: OCTPARAMS tag6 (n_bscans) = posiciones de escaneo, NO el número
# de T-chunks. Los T-chunks reales = n_bscans × n_averages (tag20).
# Ejemplo: wide_field con 5 posiciones × 21 averages → 105 T-chunks en disco.
#
#  Tipo          OCTPARAMS n_bscans × n_ascans  sw      T-chunks reales  axial
#  macular       168 × 1024                     10 mm   168              2.800 µm/px
#  optic_nerve   192 × 640                       6 mm   192              2.800 µm/px
#  angio         320 × 320                       3 mm   320 T + 320 A    2.800 µm/px
#  hd_line        18 × 1024                      8 mm   18 × n_avg       2.800 µm/px
#  wide_field      5 × 1536                     12 mm   105 (×21 avg)    2.800 µm/px
#  ultra_wide      6 × 8192                     16 mm    24 (×4 avg)     3.724 µm/px
#  ultra_wide      1 × 10240                    14 mm    21 (×21 avg)    2.800 µm/px
#  hd_macular     21 × 1024                     10 mm   231 (×11 avg)    2.800 µm/px
#  biometry       —  (MYOPI chunk presente)
#
# Reglas de detección por OCTPARAMS (opt_extractor.py):
#   n_bscans==192 and n_ascans==640            → optic_nerve
#   n_bscans in (319,320) and n_ascans<=320    → angio
#   n_ascans >= 4096                           → ultra_wide  (sw ≥ 14mm)
#   n_bscans <= 8 and n_ascans >= 1024         → wide_field  (sw ≥ 10mm, pocas posiciones)
#   n_bscans <= 25 and n_ascans >= 512         → hd_line
#   else → depende del filename (_OCT = macular, _BMETR = biometry, etc.)
#
# CHUNKS DE B-SCANS ESTRUCTURALES (T0…T_N-1)
# ───────────────────────────────────────────
#   T0…TN    B-scans OCT estructurales, comprimidos (zlib con prefijo).
#            Cabecera descomprimida: 2B id | uint32 LE width | uint32 LE height
#            Pixel data: uint8, width × height bytes (grayscale, eje rápido = A-scan).
#            N = n_bscans según OCTPARAMS tag 6.
#
# CHUNKS DE IMÁGENES EN-FACE (formato "I8")
# ──────────────────────────────────────────
#   Header: bytes[0:2] = b'I8', bytes[2:6] = uint32 LE width,
#           bytes[6:10] = uint32 LE height, bytes[10:] = width×height uint8 pixels.
#
#   EYE      — (Verificado a ojo 2026-11-15: es la FOTO EXTERNA del ojo, pupila y párpados, no un SLO
#              retiniano; en un archivo tiene un corte horizontal con las mitades desplazadas.) Imagen SLO del segmento posterior (~504×378 px uint8 grayscale).
#              Imagen de referencia de la región escaneada; alta resolución.
#   SLO      — Versión reducida del EYE (192×128 px uint8).
#              Thumbnail para localización del escaneo OCT en UI.
#   PRV      — Preview estructural 320×240 px uint8.
#              Verificado a ojo (2026-11-15, macular de 12 mm): es un B-scan de vista previa, NO una
#              proyección en-face ni un mapa de grosor.
#   FNDSRECO — Proyección en-face reconstruida del cubo OCT.
#              Dimensiones = n_ascans × n_bscans (ej. 1024×168 macular,
#              640×192 ONH, 320×320 OCTA). Orientada igual que el cubo escaneado.
#   FNDSIR   — Imagen infrarroja retiniana de la cámara de fondo del FC130 (632×632 px, recorte circular).
#              Verificado a ojo (2026-11-15): con disco óptico, vasos (borrosos) y un reflejo brillante de
#              fijación en el centro; es el SLO retiniano real. Si no hay imagen, viene en ceros o plana.
#              Con el en-face de 12 mm reescalado a 632 px el disco cae a ≲ 0.3 mm de la posición del
#              disco en FNDSIR (dos archivos): registro aproximado, sin validar contra el equipo.
#   ANGPRV   — Preview OCTA compuesta 320×320 px uint8. Solo en scans ANGIO.
#              Proyección en-face de la señal de flujo (superficial + profunda).
#
# CHUNKS DE CAPAS DE SEGMENTACIÓN (float32 comprimido)
# ──────────────────────────────────────────────────────
#   Header: uint32 width | uint32 n_frames | width×n_frames float32 (profundidad en px).
#   Valor 0.0 = posición inválida (disco óptico, sombras, fuera de campo).
#   Valor es la posición axial del límite de capa, medido desde el tope del A-scan.
#
#   TOP    — ILM (inner limiting membrane) = límite superior de la retina.
#   NFL    — Límite NFL/GCL = límite inferior del RNFL.
#            RNFL_µm = (NFL − TOP) × axial_µm/px
#   GCL    — Límite GCL/IPL = límite inferior de la capa ganglionar.
#            GCL_µm  = (GCL − NFL) × axial_µm/px
#   IPL    — Límite IPL/INL.
#   INL    — Límite INL/OPL.
#            mGCIPL_µm = (INL − NFL) × axial_µm/px  [GCL + IPL]
#   OPL    — Límite OPL/ONL.
#   ONL    — Límite ONL/IS (inner segment).
#   ELM    — External Limiting Membrane.
#   EZOS   — IS/OS junction (zona elipsoide = photoreceptor inner segment tip).
#   ISOS   — OS/RPE junction.
#   BM     — Membrana de Bruch = límite externo de la retina.
#   BOTTOM — ≈ BM (espesor total = (BOTTOM − TOP) × axial_µm/px).
#   CSI    — Cup Surface Image (solo ONH). Header: uint32 w | uint32 n | uint32 extra |
#            w×n×5 bytes. Estructura de 5B/px desconocida. En muestras analizadas:
#            todo ceros — datos C/D posiblemente en región encriptada ANALYSIS.DAT.
#   FIT    — Superficie ajustada para corrección de movimiento (solo ANGIO).
#            float32; rango 730-808 px. Referencia axial para OCTA.
#   ALIGN  — Mapa de desplazamiento A-scan para alineación (solo ANGIO).
#            float32; rango −40 a +18 px. Corrección de motion artifact en OCTA.
#
# CHUNKS DE PARÁMETROS DE ADQUISICIÓN
# ────────────────────────────────────
#   OCTPARAMS — Parámetros de escaneo (8B/registro: tag[1] | pad[2] | type[1] | value[4]):
#               type 0x12 = uint32 LE, type 0x22 = float32 LE.
#               tag 1  = protocol_version (uint32)
#               tag 2  = scan_protocol_id (uint32)
#               tag 3  = scan_width_mm (float32)  — ej. 6.0 ONH, 10.0 macular
#               tag 4  = scan_height_mm (float32)
#               tag 5  = n_ascans por B-scan (uint32)
#               tag 6  = n_bscans (uint32)
#               tag 7  = scan_mode flag (uint32; 1 = cube)
#               tag 8  = lateral_mm/A-scan (float32) → ×1000 = µm/A-scan
#               tag 9  = axial_mm/px (float32) → ×1000 = µm/px
#               tag 10 = n_ascans_raw (uint32; igual a tag 5 en la mayoría)
#               tag 11 = depth_px (uint32)
#               tag 12 = focus_distance_mm (float32; ej. 23.0)
#               tag 13 = working_distance_mm (float32; ej. 12.0)
#               tag 14 = far_field_mm (float32)
#               tag 15 = scan_depth_mm (float32; ej. 6.0 ONH)
#               tag 16 = offset_x_mm (float32)
#               tag 17 = offset_y_mm (float32)
#               tag 20 = averaging (uint32; ej. 2 = 2 B-scan average)
#               tag 21 = ring_outer_mm (float32; 3.6 mm para RNFL peripapillar)
#               tag 22 = ring_inner_mm (float32; 0.6 mm)
#               tag 23–25 = transform params (float32; rotación/escala del scan)
#   APARAMS   — Parámetros de análisis del algoritmo (mismo formato 8B/registro):
#               tag 7 = 0.15 (constante de análisis, función desconocida)
#               tag 8 = 1.7  (radio del círculo peripapillar interno en mm)
#               tag 9 = 1.8  (radio del círculo peripapillar externo en mm)
#               NOTA: estos son parámetros del algoritmo, NO resultados C/D.
#   PARAMS    — Registro de estudio: StudyInstanceUID DICOM (patrón 1\.[\d.]{10,}),
#               timestamp YYYYMMDDHHMMSS+GUID (tag 2, string), device serial (tag 4).
#               Formato de registro PARAMS: tag[1] | pad[2] | type[1] | value/length[4]
#               donde type 0x01 = string ASCII (length[4] bytes de texto a continuación).
#   DMARKERS  — Marcadores del límite del disco óptico (solo ONH):
#               uint32 n_frames + n_frames × 4 float32 [x1, y1, x2, y2].
#               x1/x2 = bordes izquierdo/derecho del disco en índice A-scan.
#               NaN = B-scan no cruza el disco. Válido en B-scans donde el disco
#               es visible (típicamente ~48 B-scans en el centro del cubo).
#   TOMOSQI   — Signal Quality Index por B-scan (solo OCT/ONH):
#               uint32 n_frames + n_frames × float32. Rango 0–1 (típico 0.83–0.91).
#               Calidad de señal por cada B-scan; útil para filtrar B-scans ruidosos.
#   TRAJ      — Posición espacial de cada B-scan en mm (solo OCT/ONH):
#               uint32 n_frames + n_frames × 4 float32 [x_start, y, x_end, y].
#               x_start = −scan_width_mm/2, x_end = +scan_width_mm/2.
#               y = posición del B-scan de −scan_width/2 a +scan_width/2 mm.
#               Ejemplo ONH 6mm: x_start=−3.0, x_end=+3.0, y de −3.0 a +3.0.
#   MYOPI     — JSON de biometría (solo BMETR): al, cct, k1, k2 (longitud axial,
#               grosor corneal central, queratometría plana/curva).
#   FNDCORR   — Parámetros de corrección del fundus (registros 8B).
#   FNDSPHOTO — Metadatos de la foto fundus: magic ff 55 aa ff + 4B flags +
#               timestamp ASCII YYYYMMDDHHMMSS (14 bytes) + transform matrix float32.
#               Si FNDSPHOTO[8:12] = ff ff ff ff: no hay foto externa capturada.
#   FNDCORRLINK — Parámetros de enlace de corrección fundus (mismo formato FNDCORR, ~77B).
#   FNDSSTNGS — Configuración de visualización del disco óptico. Contiene 5 secciones
#               repetidas (una por mapa/círculo de análisis) + 8B de cierre.
#               Registro: tag[1] | pad[2] | type[1] | value[variable]:
#                 type 0x13 = uint32 (4B value) → record 8B
#                 type 0x23 = float64 (8B value) → record 12B
#                 type 0x33 = bool/flag (1B value) → record 5B
#               Tags por sección (índice de sección = tag 0x18):
#                 tag 0x16 (22) = uint32, nº de círculos (valor fijo = 3)
#                 tag 0x18 (24) = uint32, índice de sección (0..4)
#                 tag 0x11 (17) = float64 = 0.0  (peso de visualización)
#                 tags 0x12–0x15 = float64 = 1.0 (pesos de los 4 sectores)
#                 tag 0x17 (23) = bool = 0 (flag de visibilidad)
#                 tag 0x19 (25) = uint32 = 0 (flag)
#                 tag 0x1b (27) = float32 = 1.0 (radio normalizado de círculo)
#                 tag 0x1d (29) = float32 = 0.5 (threshold de visualización)
#               NOTA: los valores 0.5 y 1.0 son CONFIGURACIÓN DE DISPLAY, no C/D.
#
# CHUNKS ESPECÍFICOS DE OCTA (solo scans ANGIO, 320fr × 320 A-scans)
# ─────────────────────────────────────────────────────────────────────────────
#   A0…A_N-1    — N cuadros de flujo OCTA (decorrelación speckle), uno por B-scan.
#                 raw ~508 kB, dec 583691 B cada uno.
#                 Formato F1 (ingeniería inversa RetinaOS 2026):
#                   bytes[0:2]  = b'F1'  magic
#                   byte[2]     = versión (0x36 observado)
#                   bytes[3:7]  = depth  uint32 LE (= 912 px axiales)
#                   bytes[7:9]  = n_ascans uint16 LE (= 320)
#                   bytes[9:11] = reservado (0x00 0x00)
#                   bytes[11:]  = float16 LE [depth × n_ascans] señal OCTA
#                 La señal es decorrelación de speckle (valores ~1.5–50000, sin unidades).
#                 MIP sobre profundidad → imagen en-face OCTA (ver compute_octa_enface).
#                 Nota: depth=912 < structural depth=992; primeros/últimos 40px excluidos.
#   ANGIOMAP_0…15 — Definición de 16 slabs de proyección OCTA (40B/mapa):
#                 uint32 map_id, uint32 n_layers, float32 top_offset_µm,
#                 uint32 ref_layer_top, float32 bot_offset_µm [+ 20B cero padding].
#                 Los offsets son relativos a la capa de referencia (e.g. ILM).
#   ANGIOMAPSORDER — Lista de 5 × uint32 map_ids activos (20B).
#                 Define qué 5 de los 16 mapas se muestran en la UI del Revo.
#                 Ejemplo observado: [2, 3, 4, 5, 6] = superficial, profunda,
#                 outer retina, choriocapillaris, slab combinado.
#   ANGPRV      — Proyección OCTA compuesta (I8, 320×320 uint8).
#                 Imagen de flujo en-face con todas las capas combinadas.
#
# CHUNKS PUNTERO (4 bytes = uint32 LE offset absoluto dentro del archivo)
# ───────────────────────────────────────────────────────────────────────
#   ANALYSIS.DAT — Puntero a región de análisis ENCRIPTADA dentro del .opt.
#                  Contiene C/D ratio, disc area, cup area y otros resultados
#                  del algoritmo Revo — no accesibles sin clave del fabricante.
#                  ¡IMPORTANTE: NO confundir con el archivo standalone analysis.dat!
#                  El archivo externo analysis.dat (generado por el SW del Revo)
#                  es un contenedor de chunks con las capas de segmentación
#                  (ONL/GCL/BOTTOM/BM/TOP/OPL/ISOS/EZOS/INL/ELM/IPL/NFL en
#                  640×192 float32, DMARKERS, TOMOSQI, FNDSSTNGS, etc.) pero
#                  **tampoco** contiene el C/D ratio — CSI es todo ceros en
#                  todas las muestras analizadas.
#   RESULTS.DAT  — Puntero a resultados biométricos ENCRIPTADOS (solo BMETR).
#   PREVIEW.DAT  — Puntero interno (uso de aplicación).
#   PARAMS.DAT   — Puntero a bloque de parámetros adicionales.
#                  El archivo externo params.dat contiene: PARAMS (StudyUID +
#                  timestamp + device serial "1936093/23"), OCTPARAMS (parámetros
#                  completos de adquisición), TRAJ (posiciones B-scan en mm),
#                  FNDSPREVIEWPARAMS. Estos son los parámetros del scan, NO C/D.
#   PATIENT.DAT  — Puntero a datos demográficos ENCRIPTADOS.
#   REMARKS.DAT  — Puntero a notas clínicas (no decodificables).
#
# CHUNKS SIN CONTENIDO CLÍNICO CONFIRMADO
# ─────────────────────────────────────────
#   PATIENT      — Datos demográficos encriptados (~192B).
#   EXAM_AI_RES  — Reserved placeholder for future AI results. Payload is 16 null
#                  bytes (zlib-compressed) in all files tested under SOCT v21.1.0.
#                  Preserved in passthrough buffer for forward compatibility with
#                  future firmware versions.
#   FNDSIMSTNGS  — Configuración de similaridad de fundus (4B).
#   FNDSPREVIEWPARAMS — Parámetros de preview (16B).
#   FNDSSTNGS    — Configuración del subsistema de fundus (183–517B, varios tipos).
#   TOMOSQI      — (ver arriba, sí tiene contenido clínico)
#
# Uso:
#   python -m transducin.revo_opt_reader archivo.opt -o Output/
#   from transducin.revo_opt_reader import read_opt, opt_to_dicom

from __future__ import annotations

import argparse
import json
import logging
import re
import struct
import zlib
from pathlib import Path

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import generate_uid

from transducin.clinical_data import normalize_study_type, protocol_name, study_description_label
from transducin.dicom_config import (
    MANUFACTURER,
    MANUFACTURER_OPTOPOL,
    MODEL_REVO,
    RETINAOS_TRANSFER_SYNTAX,
    SOP_OPT,
)
from transducin.noel_id import dob_from_noel
from transducin.source_ref import source_ref

logger = logging.getLogger(__name__)

_OPT_MAGIC = b"\xa5\xa5\xa5\xff"

# Resolución axial por defecto si OCTPARAMS no la provee (Revo FC130 documentada)
_DEFAULT_AXIAL_UM_PX = 2.800
# Radio del círculo central de Revo para CMT y ETDRS-C. 525 µm reproduce el valor central del reporte del fabricante
# (a 500 µm queda ~4 µm por debajo en ambos ojos); empírico, no documentado por el fabricante (ADR-033).
_CMT_RADIUS_UM = 525.0
# Búsqueda de la foseta en volúmenes 3D maculares: ventana alrededor del centro del volumen, suavizado y depresión mínima.
_PIT_SEARCH_RADIUS_UM = 1500.0
_PIT_SMOOTH_UM = 150.0
_PIT_MIN_CONTRAST_UM = 40.0
# SQI mínimo para incluir un B-scan en promedios sectoriales
_SQI_MIN_QUALITY = 0.50

# SOP Class para OCT multiframe (alias local para legibilidad)
_SOP_OPT = SOP_OPT


# ── Parseo de chunks ──────────────────────────────────────────────────────────


def _find_chunk_positions(data: bytes) -> list[int]:
    """Encuentra todas las posiciones del magic a5 a5 a5 ff en el archivo."""
    positions = []
    pos = 0
    while True:
        pos = data.find(_OPT_MAGIC, pos)
        if pos == -1:
            break
        positions.append(pos)
        pos += 4
    return positions


def parse_opt_chunks(data: bytes) -> dict[str, dict]:
    """Parsea todos los chunks del archivo .opt.

    Returns:
        Diccionario nombre → {offset, real_size, meta, field2}
        donde offset es el inicio de los datos del chunk y real_size es el
        tamaño calculado hasta el siguiente magic.
    """
    positions = _find_chunk_positions(data)
    chunks: dict[str, dict] = {}

    for i, p in enumerate(positions):
        pos = p + 4  # skip magic

        name_len = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if name_len == 0 or name_len > 64:
            continue

        name = data[pos : pos + name_len].rstrip(b"\x00").decode("ascii", errors="replace")
        pos += name_len
        if pos < len(data) and data[pos] == 0:
            pos += 1  # null terminator

        meta = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        field2 = struct.unpack_from("<I", data, pos)[0]
        pos += 4

        data_offset = pos
        next_magic = positions[i + 1] if i + 1 < len(positions) else len(data)
        real_size = next_magic - data_offset

        # Para nombres duplicados (PARAMS aparece dos veces) conservar el mayor
        if name not in chunks or real_size > chunks[name]["real_size"]:
            chunks[name] = {
                "offset": data_offset,
                "real_size": real_size,
                "meta": meta,
                "field2": field2,
            }

    return chunks


# Chunks que el Revo FC130 añade DESPUÉS de correr segmentación AI
# (no están presentes en el quick-save inmediato al scan).
_SEGMENTATION_MARKER_CHUNKS = ("BM", "TOP")


def has_segmentation(opt_path: str | Path) -> bool:
    """True si el .opt contiene los chunks de segmentación (BM y TOP).

    Útil para detectar si el Revo ya terminó el análisis de capas y re-guardó
    el archivo (quick-save inicial NO tiene segmentación; re-save SÍ).

    Fails closed: devuelve False ante cualquier error de parseo.
    """
    try:
        data = Path(opt_path).read_bytes()
        chunks = parse_opt_chunks(data)
        return all(name in chunks for name in _SEGMENTATION_MARKER_CHUNKS)
    except Exception:
        return False


def _decompress_block(raw: bytes) -> bytes | None:
    """Descomprime un chunk con prefijo (1 byte tipo + 4 bytes LE compressed_size)."""
    if len(raw) < 6:
        return None
    bsize = struct.unpack_from("<I", raw, 1)[0]
    if bsize == 0 or bsize > len(raw) - 5:
        # Intentar zlib directo (sin prefijo)
        if raw[:2] in (b"\x78\x01", b"\x78\x9c", b"\x78\xda"):
            try:
                return zlib.decompress(raw)
            except Exception:
                return None
        return None
    try:
        return zlib.decompress(raw[5 : 5 + bsize])
    except Exception:
        return None


# ── OCTPARAMS ────────────────────────────────────────────────────────────────


def parse_octparams(data: bytes, chunks: dict[str, dict]) -> dict:
    """Extrae parámetros de escaneo del chunk OCTPARAMS.

    Formato: registros de 8 bytes (1B tag | 2B pad | 1B type | 4B value).
    type 0x12 = uint32, type 0x22 = float32.

    Tags relevantes:
      3/4 = scan width/height en mm
      5   = A-scans por B-scan (width)
      6   = número de B-scans (n_frames)
      8   = resolución lateral en mm/A-scan
      9   = resolución axial en mm/px  ← clave para CMT
      11  = profundidad en px
      23  = posición horizontal del fóvea/disco en mm (+ = OS, - = OD)

    Returns:
        {axial_um, lateral_um, scan_width_mm, n_bscans, n_ascans, depth_px,
         scan_center_x_mm}
        Con fallbacks si el chunk no existe o no es parseable.
    """
    result = {
        "axial_um": _DEFAULT_AXIAL_UM_PX,
        "lateral_um": 9.766,
        "scan_width_mm": 10.0,
        "n_bscans": None,
        "n_ascans": None,
        "depth_px": None,
        "scan_center_x_mm": None,
    }
    c = chunks.get("OCTPARAMS")
    if not c:
        return result
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    if dec is None or len(dec) < 8:
        return result
    for i in range(0, len(dec) - 7, 8):
        tag = dec[i]
        typ = dec[i + 3]
        vraw = dec[i + 4 : i + 8]
        if typ == 0x12:
            val = struct.unpack_from("<I", vraw)[0]
        elif typ == 0x22:
            val = struct.unpack_from("<f", vraw)[0]
        else:
            continue
        if tag == 3:
            result["scan_width_mm"] = float(val)
        elif tag == 8:
            result["lateral_um"] = float(val) * 1000.0
        elif tag == 9:
            result["axial_um"] = float(val) * 1000.0
        elif tag == 5:
            result["n_ascans"] = int(val)
        elif tag == 6:
            result["n_bscans"] = int(val)
        elif tag == 11:
            result["depth_px"] = int(val)
        elif tag == 23:
            result["scan_center_x_mm"] = float(val)
    return result


# ── Capas de segmentación ─────────────────────────────────────────────────────


def extract_layer(data: bytes, chunks: dict[str, dict], name: str) -> np.ndarray | None:
    """Extrae una capa de segmentación retiniana como array (n_bscans, n_ascans) float32.

    El chunk almacena: uint32 width | uint32 n_frames | width×n_frames float32 (profundidad px).
    """
    c = chunks.get(name)
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    if dec is None or len(dec) < 12:
        return None
    width = struct.unpack_from("<I", dec, 0)[0]
    n_frames = struct.unpack_from("<I", dec, 4)[0]
    n_vals = width * n_frames
    if len(dec) < 8 + n_vals * 4:
        return None
    return np.frombuffer(dec[8 : 8 + n_vals * 4], dtype="<f4").reshape(n_frames, width)


def _extract_layer_with_fallback(data: bytes, chunks: dict[str, dict], name: str, fallback: str) -> np.ndarray | None:
    """extract_layer con fallback si el resultado es all-zeros.

    SOCT 11.5.0 guarda la capa BM como 'BOTTOM'; SOCT 21.1.2 la guarda como 'BM'.
    Si el chunk primario descomprime a todo ceros, intenta el secundario y viceversa.
    """
    arr = extract_layer(data, chunks, name)
    if arr is not None and arr.any():
        return arr
    fallback_arr = extract_layer(data, chunks, fallback)
    if fallback_arr is not None and fallback_arr.any():
        return fallback_arr
    return arr  # retorna el primario (None o zeros) si ninguno tiene datos


# Orden anatómico (de interno a externo) de los contornos nombrados por el equipo; el encabezado
# de este módulo documenta el significado de cada chunk.
_REVO_LAYER_ORDER: tuple[tuple[str, str, str], ...] = (
    ("TOP", "ILM", "documented"),
    ("NFL", "NFL/GCL", "documented"),
    ("GCL", "GCL/IPL", "documented"),
    ("IPL", "IPL/INL", "documented"),
    ("INL", "INL/OPL", "documented"),
    ("OPL", "OPL/ONL", "documented"),
    # En archivos propios (Revo 21.5, 256 cortes) el contorno ELM queda por encima del ONL en el 99.9 % de
    # las columnas: el encabezado dice "ONL/IS" para ONL, pero el orden medido lo contradice. Se ordenan
    # según el dato y ambos se marcan como inferidos hasta confirmarlos a simple vista.
    ("ELM", "ELM", "inferred"),
    ("ONL", "ONL/IS", "inferred"),
    ("EZOS", "IS/OS (zona elipsoide)", "documented"),
    ("ISOS", "OS/EPR", "documented"),
    ("BM", "Bruch (BM)", "documented"),
)


def extract_all_layers(data: bytes, chunks: dict[str, dict]) -> dict[str, np.ndarray]:
    """Contornos crudos ``{nombre_chunk: array (n_frames, n_ascans) float32}`` presentes en el archivo.

    0 = sin dato (se conserva tal cual; ``layers_for_dicom`` lo convierte a NaN). BM usa BOTTOM de respaldo.
    """
    out: dict[str, np.ndarray] = {}
    for name, _label, _status in _REVO_LAYER_ORDER:
        arr = (
            _extract_layer_with_fallback(data, chunks, "BM", "BOTTOM")
            if name == "BM"
            else extract_layer(data, chunks, name)
        )
        if arr is not None and arr.size and arr.any():
            out[name] = arr
    return out


def layers_for_dicom(
    layers: dict[str, np.ndarray] | None, n_frames: int, image_height: int
) -> tuple[dict[str, list], dict[str, tuple[str, str]], str] | None:
    """Prepara los contornos para ``encode_layers`` o devuelve ``None`` si no se puede garantizar fidelidad.

    Condiciones (si no se cumplen no se emite el bloque): hay contornos; su número de cortes coincide con el
    de B-scans escritos; ningún valor válido cae fuera de la imagen (las filas están en píxeles del B-scan).
    Los ceros del equipo se vuelven NaN. Las claves llevan prefijo de orden anatómico (``c00_ILM`` …).
    """
    if not layers or n_frames <= 0 or image_height <= 0:
        return None
    contours: dict[str, list] = {}
    labels: dict[str, tuple[str, str]] = {}
    for i, (name, label, status) in enumerate(_REVO_LAYER_ORDER):
        arr = layers.get(name)
        if arr is None:
            continue
        if arr.shape[0] != n_frames:
            return None
        a = np.where(arr > 0, arr, np.nan).astype(np.float32)
        finite = a[np.isfinite(a)]
        if finite.size == 0:
            continue
        if float(finite.max()) > image_height:
            return None
        key = f"c{i:02d}_{name}"
        contours[key] = [a[f] for f in range(n_frames)]
        labels[key] = (label, status)
    if not contours:
        return None
    note = "Contornos de segmentación embebidos por el equipo Revo (chunks nombrados); filas en píxeles del B-scan."
    return contours, labels, note


def extract_disc_center(data: bytes, chunks: dict[str, dict], params: dict) -> tuple[float, float]:
    """Extrae el centro del disco óptico desde el chunk DMARKERS.

    DMARKERS almacena: uint32 n_frames | n_frames × 4 float32 (x1, y1, x2, y2).
    x1/x2 son los bordes izquierdo/derecho del disco en A-scans (0 si no hay disco).
    Los frames NaN indican que ese B-scan no cruza el disco.

    Returns:
        (b_center, a_center) — posición del disco en índices de array (puede ser float).
        Si DMARKERS no está disponible, devuelve el centro geométrico del volumen.
    """
    n_b = params.get("n_bscans") or 192
    n_a = params.get("n_ascans") or 640
    default_b = n_b / 2.0
    default_a = n_a / 2.0

    c = chunks.get("DMARKERS")
    if not c:
        return default_b, default_a

    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    if dec is None or len(dec) < 8:
        return default_b, default_a

    n = struct.unpack_from("<I", dec, 0)[0]
    if n == 0 or len(dec) < 4 + n * 16:
        return default_b, default_a

    markers = np.frombuffer(dec[4 : 4 + n * 16], dtype="<f4").reshape(n, 4)

    valid_rows = ~np.any(np.isnan(markers), axis=1)
    if not valid_rows.any():
        return default_b, default_a

    b_indices = np.where(valid_rows)[0]
    b_center = float(b_indices.mean())
    a_centers = (markers[valid_rows, 0] + markers[valid_rows, 2]) / 2.0
    a_center = float(np.nanmean(a_centers))

    return b_center, a_center


# Un escaneo ancho que incluye el disco no está centrado en la fóvea: el centro del volumen queda cerca
# del disco. El CMT y el ETDRS se calculan en el centro del volumen, así que ahí serían falsos.
_WIDE_SCAN_MM = 9.0
_MIN_DISC_FRAMES = 10


def scan_includes_disc(data: bytes, chunks: dict[str, dict]) -> bool:
    """True si DMARKERS marca el disco óptico en al menos ``_MIN_DISC_FRAMES`` cortes."""
    c = chunks.get("DMARKERS")
    if not c:
        return False
    dec = _decompress_block(data[c["offset"] : c["offset"] + c["real_size"]])
    if dec is None or len(dec) < 8:
        return False
    n = struct.unpack_from("<I", dec, 0)[0]
    if n == 0 or len(dec) < 4 + n * 16:
        return False
    markers = np.frombuffer(dec[4 : 4 + n * 16], dtype="<f4").reshape(n, 4)
    return int((~np.any(np.isnan(markers), axis=1)).sum()) >= _MIN_DISC_FRAMES


_FOVEA_MIN_DEPTH_UM = 60.0
_FOVEA_DISC_DIST_MM = (3.0, 6.0)  # distancia disco–fóvea plausible (≈ 4.5 mm)
_FOVEA_DISC_MAX_VERT_MM = 2.5


def _nan_box_sum(a: np.ndarray, ky: int, kx: int) -> tuple[np.ndarray, np.ndarray]:
    """Suma y cuenta de valores finitos en una caja ky×kx (cumsum, sin scipy)."""
    ky |= 1
    kx |= 1
    v = np.isfinite(a).astype(float)
    a0 = np.where(np.isfinite(a), a, 0.0)

    def box(x: np.ndarray) -> np.ndarray:
        p = np.pad(x, ((ky // 2, ky // 2), (kx // 2, kx // 2)), mode="constant")
        c = p.cumsum(0)
        c = np.vstack([np.zeros((1, c.shape[1])), c])
        w = c[ky:] - c[:-ky]
        c = w.cumsum(1)
        c = np.hstack([np.zeros((c.shape[0], 1)), c])
        return c[:, kx:] - c[:, :-kx]

    return box(a0), box(v)


def detect_fovea(
    top: np.ndarray | None,
    isos: np.ndarray | None,
    params: dict,
    disc_center: tuple[float, float],
) -> dict | None:
    """Localiza la foseta foveal en un escaneo ancho que incluye el disco; ``None`` si no hay evidencia.

    Busca la mayor depresión local del grosor ILM→ISOS (anillo de 0.8–1.6 mm menos centro de 0.3 mm),
    lejos del disco y del borde. Se acepta solo si la depresión es ≥ 60 µm, está a 3–6 mm del disco y a
    ≤ 2.5 mm de él en vertical (la fóvea queda ~4.5 mm temporal y algo por debajo del disco). Es una
    estimación geométrica, no un marcador del equipo: quien la use debe decirlo.

    Devuelve ``{"b": índice_b, "a": índice_a, "depth_um", "disc_dist_mm"}`` (índices flotantes de matriz).
    """
    if top is None or isos is None or top.shape != isos.shape:
        return None
    n_b, n_a = top.shape
    bs = params["scan_width_mm"] * 1000.0 / n_b
    la = params["lateral_um"]
    ok = (isos > 0) & (top > 0)
    t = np.where(ok, (isos - top) * params["axial_um"], np.nan)
    t[(t <= 0) | (t > 700)] = np.nan
    if np.isfinite(t).mean() < 0.5:
        return None
    B, A = np.meshgrid((np.arange(n_b) - n_b / 2) * bs, (np.arange(n_a) - n_a / 2) * la, indexing="ij")
    db_um = (disc_center[0] - n_b / 2) * bs
    da_um = (disc_center[1] - n_a / 2) * la

    s_in, n_in = _nan_box_sum(t, int(1600 / bs), int(1600 / la))
    s_out, n_out = _nan_box_sum(t, int(3200 / bs), int(3200 / la))
    s_c, n_c = _nan_box_sum(t, int(300 / bs), int(300 / la))
    ring = (s_out - s_in) / np.maximum(n_out - n_in, 1)
    cen = s_c / np.maximum(n_c, 1)
    depth = ring - cen

    dist = np.hypot(B - db_um, A - da_um)
    inside = (np.abs(B) < n_b * bs / 2 - 1700) & (np.abs(A) < n_a * la / 2 - 1700)
    complete = (n_c > 0.5 * n_c.max()) & ((n_out - n_in) > 0.7 * (n_out - n_in).max())
    score = np.where((dist > 2200) & inside & complete, depth, -np.inf)
    j = np.unravel_index(np.argmax(score), score.shape)
    d_mm = float(dist[j] / 1000.0)
    vert_mm = float(abs(B[j] - db_um) / 1000.0)
    if not (
        np.isfinite(score[j])
        and score[j] >= _FOVEA_MIN_DEPTH_UM
        and _FOVEA_DISC_DIST_MM[0] <= d_mm <= _FOVEA_DISC_DIST_MM[1]
        and vert_mm <= _FOVEA_DISC_MAX_VERT_MM
    ):
        return None
    return {"b": float(j[0]), "a": float(j[1]), "depth_um": float(score[j]), "disc_dist_mm": d_mm}


def find_foveal_pit(
    top: np.ndarray | None,
    bm: np.ndarray | None,
    params: dict,
    sqi: np.ndarray | None = None,
    search_radius_um: float = _PIT_SEARCH_RADIUS_UM,
    smooth_um: float = _PIT_SMOOTH_UM,
    min_contrast_um: float = _PIT_MIN_CONTRAST_UM,
) -> dict | None:
    """Foseta foveal en un volumen 3D macular sin disco; ``None`` si no hay depresión creíble.

    Mínimo del espesor ILM→BM suavizado (caja de ``smooth_um``) dentro de ``search_radius_um`` del centro del volumen. Se acepta
    solo si el espesor medio de un anillo de 0.8–1.5 mm alrededor supera al del mínimo en ``min_contrast_um`` o más. El reporte del
    fabricante centra su rejilla en la foseta y no en el centro del volumen (en un ojo izquierdo, ~170 µm de diferencia; ADR-033).
    Es una estimación geométrica, no un marcador del equipo: quien la use debe decirlo (``method``).

    Devuelve ``{"b", "a", "depth_um", "method"}`` (índices flotantes de matriz) o ``None`` (se usa entonces el centro del volumen).
    """
    if top is None or bm is None or top.shape != bm.shape:
        return None
    n_b, n_a = top.shape
    bs = params["scan_width_mm"] * 1000.0 / n_b
    la = params["lateral_um"]
    if bs > 100.0 or la > 100.0:  # sin densidad suficiente de B-scans no hay foseta que localizar
        return None
    t = _apply_sqi_mask((bm - top) * params["axial_um"], sqi)
    t = np.where((t > 0) & (t < 800), t, np.nan)
    if np.isfinite(t).mean() < 0.5:
        return None
    s, n = _nan_box_sum(t, max(1, int(smooth_um / bs)), max(1, int(smooth_um / la)))
    sm = np.where(n > 0.5 * n.max(), s / np.maximum(n, 1), np.nan)
    B, A = np.meshgrid((np.arange(n_b) - n_b // 2) * bs, (np.arange(n_a) - n_a // 2) * la, indexing="ij")
    window = np.where(np.hypot(B, A) < search_radius_um, sm, np.nan)
    if not np.isfinite(window).any():
        return None
    j = np.unravel_index(np.nanargmin(window), window.shape)
    ring = (np.hypot((np.arange(n_b)[:, None] - j[0]) * bs, (np.arange(n_a)[None, :] - j[1]) * la) >= 800.0) & (
        np.hypot((np.arange(n_b)[:, None] - j[0]) * bs, (np.arange(n_a)[None, :] - j[1]) * la) < 1500.0
    )
    vals = t[ring]
    vals = vals[np.isfinite(vals)]
    if vals.size < 50:
        return None
    depth = float(vals.mean() - sm[j])
    if not np.isfinite(depth) or depth < min_contrast_um:
        return None
    return {"b": float(j[0]), "a": float(j[1]), "depth_um": depth, "method": "foveal_pit_min_thickness"}


def compute_peripapillary_rnfl(
    nfl: np.ndarray,
    top: np.ndarray,
    params: dict,
    laterality: str = "R",
    b_center: float | None = None,
    a_center: float | None = None,
    ring_radius_um: float = 1750.0,
    ring_width_um: float = 100.0,
) -> object | None:
    """Calcula RNFL peripapillar en sectores S/I/N/T desde cubo de disco óptico.

    El RNFL peripapillar se mide sobre un anillo de 0.10 mm de grosor con diámetro interno de 3.40 mm (radio central 1750 µm,
    como en el reporte del equipo; ADR-033) centrado en el disco óptico. Es la métrica primaria de glaucoma en scans de ONH.

    Convención de capas Revo FC130:
      TOP  — ILM (inner limiting membrane) = límite superior del RNFL
      NFL  — límite NFL/GCL = límite inferior del RNFL
      RNFL_µm = (NFL − TOP) × axial_um/px

    Convención de eje y sectores:
      B creciente → inferior; A creciente → derecha de imagen.
      Ángulo = atan2(−B, x_temporal), con la orientación validada de Revo (``REVO_VALIDATED``, ADR-033): el índice de A-scan
      crece hacia nasal en OD y hacia temporal en OS (el marco crudo es el del visor):
        OD (derecho): temporal = A < 0 (lado izquierdo de imagen)
        OS (izquierdo): temporal = A > 0 (lado derecho de imagen)
      T: [−45°, 45°)   S: [45°, 135°)
      N: [135°, 180°) ∪ [−180°, −135°)   I: [−135°, −45°)

    Args:
        nfl:           Capa NFL/GCL (n_bscans, n_ascans) float32.
        top:           Capa ILM/TOP (n_bscans, n_ascans) float32.
        params:        OCTPARAMS del scan (axial_um, lateral_um, scan_width_mm).
        laterality:    "R"/"OD" o "L"/"OS".
        b_center:      Índice B-scan del centro del disco (None = centro geométrico).
        a_center:      Índice A-scan del centro del disco (None = centro geométrico).
        ring_radius_um: Radio central del anillo (defecto 1750 µm: diámetro interno 3.4 mm + 0.10 mm de grosor).
        ring_width_um:  Grosor del anillo (defecto 100 µm).

    Returns:
        RNFLSectors con global_avg, superior, inferior, nasal, temporal en µm, o None.
    """
    from transducin.clinical_data import TSNIT_STEP_DEG, RNFLSectors

    if nfl is None or top is None or nfl.shape != top.shape:
        return None

    n_b, n_a = nfl.shape
    axial_um = params["axial_um"]
    lateral_um = params["lateral_um"]
    bscan_um = params["scan_width_mm"] * 1000.0 / n_b

    b0 = b_center if b_center is not None else n_b / 2.0
    a0 = a_center if a_center is not None else n_a / 2.0

    thickness = (nfl - top) * axial_um  # RNFL en µm

    db = (np.arange(n_b) - b0) * bscan_um  # µm desde centro; positivo = inferior
    da = (np.arange(n_a) - a0) * lateral_um  # µm desde centro; positivo = derecha
    B, A = np.meshgrid(db, da, indexing="ij")
    R = np.sqrt(B**2 + A**2)

    r_min = ring_radius_um - ring_width_um / 2
    r_max = ring_radius_um + ring_width_um / 2
    ring = (R >= r_min) & (R < r_max)

    # Orientación validada de Revo (ADR-033): A crece hacia nasal en OD y hacia temporal en OS.
    from transducin.etdrs import REVO_VALIDATED

    right_eye = laterality.upper() in ("R", "OD")
    toward_nasal = REVO_VALIDATED.ascan_toward_nasal_od if right_eye else REVO_VALIDATED.ascan_toward_nasal_os
    x_temporal = -A if toward_nasal else A
    angles = np.degrees(np.arctan2(-B, x_temporal))  # temporal a 0°

    valid = (thickness > 0) & (thickness < 250)

    def _sector(a_min: float, a_max: float) -> float | None:
        if a_min < a_max:
            m = (angles >= a_min) & (angles < a_max)
        else:
            m = (angles >= a_min) | (angles < a_max)
        m &= ring & valid
        return float(np.mean(thickness[m])) if int(m.sum()) >= 5 else None

    g = _sector(-180.0, 180.0)
    if g is None:
        return None

    def _wrap(a: float) -> float:
        return (a + 180.0) % 360.0 - 180.0

    def _centered(center_deg: float, half_width: float) -> float | None:
        return _sector(_wrap(center_deg - half_width), _wrap(center_deg + half_width))

    # Horas de reloj como en la foto de fondo: ángulo de imagen φ (0 = derecha, 90 = arriba).
    # En OD la derecha de la imagen es nasal (φ = 180 − θ); en OS es temporal (φ = θ).
    clock: list[float | None] = []
    for hour in range(1, 13):
        phi = 90.0 - 30.0 * (hour % 12)
        theta = 180.0 - phi if right_eye else phi
        clock.append(_centered(theta, 15.0))

    step = TSNIT_STEP_DEG
    tsnit = [_centered(float(k * step), step / 2.0) for k in range(360 // step)]
    present = [v for v in tsnit if v is not None]
    profile_sd = float(np.std(present)) if len(present) == len(tsnit) else None

    return RNFLSectors(
        global_avg=g,
        superior=_sector(45.0, 135.0),
        inferior=_sector(-135.0, -45.0),
        nasal=_sector(135.0, -135.0),  # wraps through ±180°
        temporal=_sector(-45.0, 45.0),
        hemi_superior=_sector(0.0, 180.0),
        hemi_inferior=_sector(-180.0, 0.0),
        clock_hours=clock,
        tsnit=tsnit,
        profile_sd=profile_sd,
    )


def _apply_sqi_mask(arr: np.ndarray, sqi: np.ndarray | None) -> np.ndarray:
    """Zeroes B-scan rows cuyo SQI < _SQI_MIN_QUALITY.

    Args:
        arr: (n_bscans, n_ascans) thickness o layer array.
        sqi: (n_bscans,) float32 SQI, o None para no filtrar.

    Returns:
        arr sin modificar si sqi es None o mismatch; copia con filas malas a 0.0 si hay filtrado.
    """
    if sqi is None or len(sqi) != arr.shape[0]:
        return arr
    bad = sqi < _SQI_MIN_QUALITY
    if not bad.any():
        return arr
    out = arr.copy()
    out[bad] = 0.0
    return out


def compute_cmt(
    top: np.ndarray,
    bm: np.ndarray,
    params: dict,
    sqi: np.ndarray | None = None,
    center: tuple[float, float] | None = None,
) -> float | None:
    """Calcula CMT (Central Macular Thickness) en µm.

    CMT = mean(BM − TOP) en el círculo central de 1mm de diámetro (R < 500 µm).
    TOP = ILM (límite superior de retina); BM = membrana de Bruch (límite externo).
    Grosor total de retina desde ILM hasta BM.

    Args:
        top:    Capa TOP/ILM (n_bscans, n_ascans) float32 — posición axial en px.
        bm:     Capa BM (n_bscans, n_ascans) float32 — posición axial en px.
        params: Diccionario de parse_octparams() con resoluciones y dimensiones.
        sqi:    (n_bscans,) SQI por frame; B-scans con SQI < _SQI_MIN_QUALITY se excluyen.

    Returns:
        CMT en µm, o None si no hay datos válidos.
    """
    if top is None or bm is None:
        return None
    if top.shape != bm.shape:
        return None

    axial_um = params["axial_um"]
    lateral_um = params["lateral_um"]
    n_b, n_a = top.shape
    bscan_um = params["scan_width_mm"] * 1000.0 / n_b

    thickness_um = _apply_sqi_mask((bm - top) * axial_um, sqi)

    b0, a0 = center if center is not None else (n_b // 2, n_a // 2)
    db = (np.arange(n_b) - b0) * bscan_um
    da = (np.arange(n_a) - a0) * lateral_um
    B, A = np.meshgrid(db, da, indexing="ij")
    R = np.sqrt(B**2 + A**2)

    valid = (R < _CMT_RADIUS_UM) & (thickness_um > 0) & (thickness_um < 800)
    if not valid.any():
        return None

    return float(thickness_um[valid].mean())


def _sector_means(
    thickness: np.ndarray,
    params: dict,
    laterality: str,
    r_inner_um: float,
    r_outer_um: float,
    sqi: np.ndarray | None = None,
    center: tuple[float, float] | None = None,
    orientation=None,
) -> dict:
    """Retorna medias por sector S/I/N/T + global en un anillo radial.

    ``orientation`` (``transducin.etdrs.Orientation``): si se da, el lado nasal sale de ella (Revo: ``REVO_VALIDATED``, ADR-033);
    sin ella se conserva la regla heredada (OD nasal a la izquierda), que no está validada y la usan Spectralis y Topcon.
    """
    lateral_um = params["lateral_um"]
    n_b, n_a = thickness.shape
    bscan_um = (params["scan_width_mm"] * 1000.0) / n_b

    thickness = _apply_sqi_mask(thickness, sqi)
    valid = (thickness > 0) & (thickness < 800)
    b0, a0 = center if center is not None else (n_b // 2, n_a // 2)
    db = (np.arange(n_b) - b0) * bscan_um
    da = (np.arange(n_a) - a0) * lateral_um
    B, A = np.meshgrid(db, da, indexing="ij")
    R = np.sqrt(B**2 + A**2)

    ring = (R >= r_inner_um) & (R < r_outer_um)
    m_S = B < 0
    m_I = B >= 0
    right_eye = laterality.upper() in ("R", "OD")
    if orientation is not None:
        toward_nasal = orientation.ascan_toward_nasal_od if right_eye else orientation.ascan_toward_nasal_os
        if orientation.row0_side != "superior":
            m_S, m_I = B > 0, B <= 0
        m_N, m_T = (A > 0, A <= 0) if toward_nasal else (A < 0, A >= 0)
    elif right_eye:
        m_T, m_N = A > 0, A <= 0
    else:
        m_T, m_N = A < 0, A >= 0

    def _m(mask):
        m = mask & valid
        return float(np.mean(thickness[m])) if int(m.sum()) >= 10 else None

    return {
        "global": _m(ring),
        "superior": _m(ring & m_S),
        "inferior": _m(ring & m_I),
        "nasal": _m(ring & m_N),
        "temporal": _m(ring & m_T),
    }


GANGLION_INNER_UM = (500.0, 600.0)  # radio vertical, horizontal
GANGLION_OUTER_UM = (2000.0, 2400.0)
GANGLION_SECTORS_DEG = {
    "S": (60, 120),
    "SN": (0, 60),
    "IN": (300, 360),
    "I": (240, 300),
    "IT": (180, 240),
    "ST": (120, 180),
}


def compute_ganglion_grid(
    inner: np.ndarray | None,
    outer: np.ndarray | None,
    params: dict,
    laterality: str,
    center: tuple[float, float] | None = None,
    sqi: np.ndarray | None = None,
):
    """Espesor ``outer − inner`` en el anillo elíptico de la vista «Ganglionar» del Revo.

    Comparado con el reporte del equipo (2 ojos, 26-feb-2026) para «Espesor NFL» (NFL − TOP): promedio y mínimo
    a ≤ 1 µm, sectores a ≤ 3 µm. Orientación Revo validada (ADR-033).
    """
    from transducin.clinical_data import GanglionGrid
    from transducin.etdrs import REVO_VALIDATED

    if inner is None or outer is None or inner.shape != outer.shape:
        return None
    n_b, n_a = inner.shape
    thickness = _apply_sqi_mask((outer - inner) * params["axial_um"], sqi)
    valid = (thickness > 0) & (thickness < 300)
    b0, a0 = center if center is not None else (n_b / 2.0, n_a / 2.0)
    bscan_um = params["scan_width_mm"] * 1000.0 / n_b
    B, A = np.meshgrid((np.arange(n_b) - b0) * bscan_um, (np.arange(n_a) - a0) * params["lateral_um"], indexing="ij")
    (rvi, rhi), (rvo, rho) = GANGLION_INNER_UM, GANGLION_OUTER_UM
    ring = ((B / rvi) ** 2 + (A / rhi) ** 2 >= 1) & ((B / rvo) ** 2 + (A / rho) ** 2 < 1) & valid
    if int(ring.sum()) < 50:
        return None
    right_eye = laterality.upper() in ("R", "OD")
    toward_nasal = REVO_VALIDATED.ascan_toward_nasal_od if right_eye else REVO_VALIDATED.ascan_toward_nasal_os
    x_nasal = A if toward_nasal else -A
    angles = np.degrees(np.arctan2(-B, x_nasal)) % 360.0  # 0 = nasal, 90 = superior

    def _mean(lo: float, hi: float) -> float | None:
        m = ring & (angles >= lo) & (angles < hi)
        return float(thickness[m].mean()) if int(m.sum()) >= 10 else None

    return GanglionGrid(
        average=float(thickness[ring].mean()),
        minimum=float(np.percentile(thickness[ring], 1)),
        **{k: _mean(lo, hi) for k, (lo, hi) in GANGLION_SECTORS_DEG.items()},
        hemi_superior=_mean(0, 180),
        hemi_inferior=_mean(180, 360),
    )


def compute_rnfl_sectors(
    nfl: np.ndarray,
    gcl: np.ndarray,
    params: dict,
    laterality: str = "L",
    sqi: np.ndarray | None = None,
    center: tuple[float, float] | None = None,
    orientation=None,
) -> object | None:
    """Calcula RNFL macular (GCL − NFL) en sectores S/I/N/T dentro de anillo 1–6mm.

    Nota: este es el RNFL macular (mRNFL), no el peripapillar. Para RNFL
    peripapillar se requiere el scan circular de disco óptico.

    Returns:
        RNFLSectors o None.
    """
    from transducin.clinical_data import RNFLSectors

    if nfl is None or gcl is None or nfl.shape != gcl.shape:
        return None

    thickness = (gcl - nfl) * params["axial_um"]
    s = _sector_means(
        thickness, params, laterality, r_inner_um=500, r_outer_um=3000, sqi=sqi, center=center, orientation=orientation
    )
    if s["global"] is None:
        return None
    return RNFLSectors(
        global_avg=s["global"],
        superior=s["superior"],
        inferior=s["inferior"],
        nasal=s["nasal"],
        temporal=s["temporal"],
    )


def compute_gcl_ipl(
    gcl: np.ndarray,
    inl: np.ndarray,
    params: dict,
    laterality: str = "L",
    sqi: np.ndarray | None = None,
    center: tuple[float, float] | None = None,
    orientation=None,
) -> object | None:
    """Calcula mGCIPL (GCL + IPL) en sectores S/I/N/T en anillo 1–6mm.

    mGCIPL = grosor entre límite interno GCL (= límite externo NFL) y
    límite interno INL. Es el marcador estándar de pérdida ganglionar
    en escáneres maculares (más sensible que RNFL macular solo).

    Returns:
        RNFLSectors reutilizado como contenedor (mismo esquema de sectores).
    """
    from transducin.clinical_data import RNFLSectors

    if gcl is None or inl is None or gcl.shape != inl.shape:
        return None

    thickness = (inl - gcl) * params["axial_um"]
    s = _sector_means(
        thickness, params, laterality, r_inner_um=500, r_outer_um=3000, sqi=sqi, center=center, orientation=orientation
    )
    if s["global"] is None:
        return None
    return RNFLSectors(
        global_avg=s["global"],
        superior=s["superior"],
        inferior=s["inferior"],
        nasal=s["nasal"],
        temporal=s["temporal"],
    )


# Mínimo = p0.1 y máximo = p99.9 del subcampo: a pocas µm del Revo sin depender de un solo
# píxel con ruido.
ETDRS_MIN_PCT = 0.1


def compute_etdrs(
    top: np.ndarray,
    bm: np.ndarray,
    params: dict,
    laterality: str = "L",
    sqi: np.ndarray | None = None,
    center: tuple[float, float] | None = None,
    orientation=None,
) -> object | None:
    """Calcula ETDRS 9 sectores del grosor retinal (BM − TOP/ILM).

    Sin ``orientation`` se conserva el cálculo heredado (S/I y N/T como medios anillos que se solapan, orientación supuesta y
    círculo central de 500 µm), que siguen usando Spectralis y Topcon. Con ``orientation`` (Revo: ``REVO_VALIDATED``, ADR-033) se
    usan nueve regiones disjuntas con cuadrantes de 90°, el lado nasal de la orientación y el círculo central de Revo (525 µm).

    Grilla estándar ETDRS (diámetros):
      C  — círculo central 1mm  (r < 500µm)
      S1/N1/I1/T1 — anillo interno 3mm  (500µm ≤ r < 1500µm)
      S2/N2/I2/T2 — anillo externo 6mm  (1500µm ≤ r < 3000µm)

    El eje B-scan (vertical en imagen) es superior-inferior:
      B-scan 0 = superior, B-scan N-1 = inferior.
    El eje A-scan (horizontal) es nasal-temporal según lateralidad:
      OS: izquierda = temporal, derecha = nasal
      OD: izquierda = nasal,    derecha = temporal

    Args:
        top: Capa TOP/ILM (n_bscans, n_ascans) — límite interno de retina.
        bm:  Capa BM (n_bscans, n_ascans) — límite externo de retina.

    Returns:
        ETDRSGrid o None si no hay datos suficientes.
    """
    from transducin.clinical_data import ETDRSGrid

    if top is None or bm is None or top.shape != bm.shape:
        return None

    axial_um = params["axial_um"]
    lateral_um = params["lateral_um"]
    n_b, n_a = top.shape
    bscan_um = (params["scan_width_mm"] * 1000.0) / n_b

    thickness = _apply_sqi_mask((bm - top) * axial_um, sqi)  # (n_b, n_a) en µm
    valid = (thickness > 0) & (thickness < 800)

    b0, a0 = center if center is not None else (n_b // 2, n_a // 2)

    if orientation is not None:
        from transducin.clinical_data import ETDRSGrid as _Grid
        from transducin.etdrs import REVO_RADII_UM, Center, region_masks

        masks = region_masks(
            thickness.shape, lateral_um, bscan_um, laterality, orientation, Center(b0, a0, "revo", False), REVO_RADII_UM
        )

        def _region_mean(name: str) -> float | None:
            m = masks[name] & valid
            return float(np.mean(thickness[m])) if int(m.sum()) >= 10 else None

        names = ("C", "S1", "N1", "I1", "T1", "S2", "N2", "I2", "T2")
        g = _Grid(**{name: _region_mean(name) for name in names})
        g.minimum, g.maximum = {}, {}
        for name in names:
            m = masks[name] & valid
            if int(m.sum()) >= 10:
                g.minimum[name] = float(np.percentile(thickness[m], ETDRS_MIN_PCT))
                g.maximum[name] = float(np.percentile(thickness[m], 100 - ETDRS_MIN_PCT))
        return (
            g if any(getattr(g, n) is not None for n in ("C", "S1", "N1", "I1", "T1", "S2", "N2", "I2", "T2")) else None
        )

    # Distancias en µm respecto al centro (del volumen, o la fóvea si se da ``center``)
    db = (np.arange(n_b) - b0) * bscan_um  # positivo = inferior
    da = (np.arange(n_a) - a0) * lateral_um  # positivo = derecha de la imagen
    B, A = np.meshgrid(db, da, indexing="ij")  # (n_b, n_a)
    R = np.sqrt(B**2 + A**2)

    # Anillos
    m_center = R < 500
    m_inner = (R >= 500) & (R < 1500)
    m_outer = (R >= 1500) & (R < 3000)

    # Superior/Inferior: eje B (db < 0 = superior)
    m_S = B < 0
    m_I = B >= 0

    # Temporal/Nasal: eje A, invertido según lateralidad
    if laterality.upper() in ("R", "OD"):
        m_T = A > 0  # temporal al lado derecho para OD
        m_N = A <= 0
    else:  # OS / L
        m_T = A < 0  # temporal al lado izquierdo para OS
        m_N = A >= 0

    def _mean(mask: np.ndarray) -> float | None:
        m = mask & valid
        if int(m.sum()) < 10:
            return None
        return float(np.mean(thickness[m]))

    grid = ETDRSGrid(
        C=_mean(m_center),
        S1=_mean(m_inner & m_S),
        N1=_mean(m_inner & m_N),
        I1=_mean(m_inner & m_I),
        T1=_mean(m_inner & m_T),
        S2=_mean(m_outer & m_S),
        N2=_mean(m_outer & m_N),
        I2=_mean(m_outer & m_I),
        T2=_mean(m_outer & m_T),
    )
    fields = (grid.C, grid.S1, grid.N1, grid.I1, grid.T1, grid.S2, grid.N2, grid.I2, grid.T2)
    return grid if any(v is not None for v in fields) else None


def _read_dmarkers(data: bytes, chunks: dict[str, dict]) -> np.ndarray | None:
    """DMARKERS → array (n_bscans, 4) float32 [x1, y1, x2, y2] o None.

    x = columna A-scan, y = fila axial (px, 0 = vítreo) de las dos puntas del borde del disco
    en cada B-scan; NaN si el corte no cruza el disco (ADR-034).
    """
    c = chunks.get("DMARKERS")
    if not c:
        return None
    dec = _decompress_block(data[c["offset"] : c["offset"] + c["real_size"]])
    if dec is None or len(dec) < 8:
        return None
    n_dm = struct.unpack_from("<I", dec, 0)[0]
    if n_dm == 0 or len(dec) < 4 + n_dm * 16:
        return None
    return np.frombuffer(dec[4 : 4 + n_dm * 16], dtype="<f4").reshape(n_dm, 4).astype(float)


def _rim_disc_profile(disc: np.ndarray, cup: np.ndarray, lat_mm: float, sp_mm: float) -> tuple[float | None, int]:
    """Mínimo borde/disco y grados sin borde, con un radio por grado desde el centroide del disco.

    Borde = distancia del margen del disco a la copa en ese radio; disco = diámetro que pasa por el centro en esa
    dirección. Un radio cuenta como «sin borde» cuando la copa llega al margen (menos de un paso de muestreo).
    """
    if not disc.any():
        return None, 0
    cy, cx = np.argwhere(disc).mean(axis=0)
    step = 0.004  # mm
    r = np.arange(0.0, 3.0, step)
    th = np.radians(np.arange(360))[:, None]
    yy = np.round(cy + r * np.sin(th) / sp_mm).astype(int)
    xx = np.round(cx + r * np.cos(th) / lat_mm).astype(int)
    inside = (yy >= 0) & (yy < disc.shape[0]) & (xx >= 0) & (xx < disc.shape[1])
    yy, xx = np.where(inside, yy, 0), np.where(inside, xx, 0)
    disc_r = np.where(disc[yy, xx] & inside, r, 0.0).max(axis=1)
    cup_r = np.where(cup[yy, xx] & inside, r, 0.0).max(axis=1)
    diameter = disc_r + np.roll(disc_r, 180)
    if not (diameter > 0).all():
        return None, 0
    width = np.clip(disc_r - cup_r, 0.0, None)
    return float((width / diameter).min()), int((width < max(lat_mm, sp_mm)).sum()) if cup.any() else 0


def ddls_stage(rim_disc_min: float, no_rim_deg: int, disc_diameter_mm: float) -> int:
    """Etapa DDLS 1–10 (Spaeth): mínimo borde/disco corregido por tamaño; sin borde, por los grados que faltan.

    Disco pequeño < 1.5 mm, mediano 1.5–2.0, grande > 2.0 (diámetro vertical).
    """
    shift = 1 if disc_diameter_mm < 1.5 else -1 if disc_diameter_mm > 2.0 else 0
    if no_rim_deg > 0:
        stage = 6 + sum(no_rim_deg > limit for limit in (45, 90, 180, 270))
    else:
        stage = 5 - min(4, int(round(rim_disc_min, 3) * 10 + 1e-9))
    return min(10, max(1, stage + shift))


def disc_metrics_from_markers(
    top: np.ndarray,
    markers: np.ndarray,
    params: dict,
    cup_offset_um: float = 150.0,
) -> dict | None:
    """Métricas del disco óptico desde la ILM (TOP) y los marcadores DMARKERS (ADR-034).

    Copa = A-scans cuya ILM queda por debajo del plano que une las dos puntas del borde del
    disco (x1, y1)–(x2, y2), desplazado ``cup_offset_um`` hacia el vítreo. Las profundidades se
    miden desde ese plano desplazado. Reproduce el reporte del Revo FC130 (SOCT 21.5.x).

    Si algún corte con disco no trae filas axiales utilizables (y NaN, ≤ 0 o fuera del B-scan),
    se usa en todo el volumen el método anterior: referencia = ILM media de los márgenes del disco
    + ``cup_offset_um`` (``cup_method = "ilm_rim_threshold"``). Nunca se mezclan los dos.

    Áreas: proyección en-face. Diámetros: disco/copa horizontal = ancho máximo en un corte;
    vertical = nº de cortes con disco/copa × separación entre cortes.

    Returns:
        dict con cdr (razón de áreas), vcdr, hcdr, disc_area_mm2, cup_area_mm2, rim_area_mm2,
        cup_vol_mm3, cup_depth_mean_mm, cup_depth_max_mm, disc_diam_h_mm, disc_diam_v_mm,
        cup_diam_h_mm, cup_diam_v_mm y cup_method; None si no hay disco suficiente.
    """
    if top is None or markers is None:
        return None
    n_b, n_a = top.shape
    axial_um = params["axial_um"]
    lat_mm = params["lateral_um"] / 1000.0
    sp_mm = params["scan_width_mm"] / n_b
    offset_px = cup_offset_um / axial_um

    rows = []  # (b, x1, y1, x2, y2) con x1 < x2
    for b in range(min(len(markers), n_b)):
        x1, y1, x2, y2 = markers[b]
        if np.isnan(x1) or np.isnan(x2):
            continue
        if x1 > x2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        x1, x2 = max(0.0, x1), min(float(n_a - 1), x2)
        # Todos los cortes con marcadores cuentan para el diámetro vertical del disco, como en el
        # reporte; los periféricos estrechos no tienen copa, así que no diluyen las razones (ADR-034).
        if x2 - x1 <= 0:
            continue
        rows.append((b, x1, y1, x2, y2))
    if len(rows) < 3:
        return None

    depth_px = params.get("depth_px") or 1024  # alto del B-scan; 1024 si OCTPARAMS no lo trae

    def _y_ok(y: float) -> bool:
        return bool(np.isfinite(y) and 0 < y < depth_px)

    use_plane = all(_y_ok(y1) and _y_ok(y2) for _, _, y1, _, y2 in rows)

    disc_w_max = 0.0
    disc_area = cup_area = cup_vol = 0.0
    cup_cols_max = 0
    cup_rows = 0
    rim_vol = 0.0
    disc_mask = np.zeros(top.shape, dtype=bool)
    cup_mask = np.zeros(top.shape, dtype=bool)
    depths: list[np.ndarray] = []
    for b, x1, y1, x2, y2 in rows:
        a, e = int(np.ceil(x1)), int(np.floor(x2))
        disc_w_max = max(disc_w_max, x2 - x1)
        disc_area += (x2 - x1) * lat_mm * sp_mm
        xs = np.arange(a, e + 1)
        ilm = top[b, a : e + 1].astype(float)
        valid = ilm > 0
        if use_plane:
            ref = y1 + (y2 - y1) * (xs - x1) / (x2 - x1) - offset_px
        else:
            margin = min(3, max(1, len(xs) // 6))
            rim = np.concatenate([ilm[:margin], ilm[-margin:]])
            rim = rim[rim > 0]
            if len(rim) == 0:
                continue
            ref = np.full(len(xs), rim.mean() + offset_px)
        cup = valid & (ilm > ref)
        rim = valid & ~cup
        rim_vol += float((ref[rim] - ilm[rim]).sum()) * axial_um / 1000.0 * lat_mm * sp_mm
        disc_mask[b, a : e + 1] = True
        cup_mask[b, a : e + 1] = cup
        if not cup.any():
            continue
        cup_rows += 1
        cup_cols_max = max(cup_cols_max, int(cup.sum()))
        cup_area += cup.sum() * lat_mm * sp_mm
        d = (ilm[cup] - ref[cup]) * axial_um / 1000.0
        cup_vol += float(d.sum()) * lat_mm * sp_mm
        depths.append(d)

    disc_h = disc_w_max * lat_mm
    disc_v = len(rows) * sp_mm
    cup_h = cup_cols_max * lat_mm
    cup_v = cup_rows * sp_mm
    if disc_h <= 0 or disc_area <= 0:
        return None
    all_d = np.concatenate(depths) if depths else np.zeros(0)
    rim_min, no_rim_deg = _rim_disc_profile(disc_mask, cup_mask, lat_mm, sp_mm)
    return {
        "rim_vol_mm3": round(rim_vol, 4),
        "rim_disc_min": None if rim_min is None else round(rim_min, 3),
        "ddls": None if rim_min is None else ddls_stage(rim_min, no_rim_deg, disc_v),
        "cup_vh_ratio": round(cup_v / cup_h, 3) if cup_h > 0 else None,
        "cdr": round(float(np.clip(cup_area / disc_area, 0.0, 1.0)), 3),
        "vcdr": round(float(np.clip(cup_v / disc_v, 0.0, 1.0)), 3),
        "hcdr": round(float(np.clip(cup_h / disc_h, 0.0, 1.0)), 3),
        "disc_area_mm2": round(float(disc_area), 4),
        "cup_area_mm2": round(float(cup_area), 4),
        "rim_area_mm2": round(float(max(0.0, disc_area - cup_area)), 4),
        "cup_vol_mm3": round(cup_vol, 4),
        "cup_depth_mean_mm": round(float(all_d.mean()), 3) if all_d.size else 0.0,
        "cup_depth_max_mm": round(float(all_d.max()), 3) if all_d.size else 0.0,
        "disc_diam_h_mm": round(float(disc_h), 3),
        "disc_diam_v_mm": round(disc_v, 3),
        "cup_diam_h_mm": round(cup_h, 3),
        "cup_diam_v_mm": round(cup_v, 3),
        "cup_method": "dmarkers_plane" if use_plane else "ilm_rim_threshold",
    }


def compute_disc_metrics(
    top: np.ndarray,
    data: bytes,
    chunks: dict[str, dict],
    params: dict,
    cup_depth_threshold_um: float = 150.0,
) -> dict | None:
    """Métricas del disco óptico de un .opt Revo (ADR-034). Ver ``disc_metrics_from_markers``."""
    if top is None:
        return None
    markers = _read_dmarkers(data, chunks)
    if markers is None:
        return None
    return disc_metrics_from_markers(top, markers, params, cup_depth_threshold_um)


def compute_cup_disc_ratio(
    top: np.ndarray,
    data: bytes,
    chunks: dict[str, dict],
    params: dict,
    cup_depth_threshold_um: float = 150.0,
) -> float | None:
    """Wrapper de compatibilidad → retorna solo el CDR float.

    Usar compute_disc_metrics() para obtener VCDR, disc_area y rim_area.
    """
    m = compute_disc_metrics(top, data, chunks, params, cup_depth_threshold_um)
    return m["cdr"] if m else None


# ── Extracción de B-scans ────────────────────────────────────────────────────


def _decode_bscan(raw_chunk: bytes) -> np.ndarray | None:
    """Descomprime y decodifica un chunk T-N en un array numpy (alto, ancho) uint8."""
    decompressed = _decompress_block(raw_chunk)
    if decompressed is None or len(decompressed) < 10:
        return None

    # Cabecera: 2 bytes id + uint32 width + uint32 height
    width = struct.unpack_from("<I", decompressed, 2)[0]
    height = struct.unpack_from("<I", decompressed, 6)[0]

    expected = width * height
    pixel_data = decompressed[10:]
    if len(pixel_data) < expected:
        return None

    return np.frombuffer(pixel_data[:expected], dtype=np.uint8).reshape(height, width)


def compute_octa_enface(
    data: bytes,
    chunks: dict[str, dict],
    percentile_low: float = 5.0,
    percentile_high: float = 99.5,
) -> np.ndarray | None:
    """Genera imagen en-face OCTA (MIP log) desde los chunks A0…AN.

    Formato F1 del Revo FC130 (ingeniería inversa RetinaOS 2026):
      header 11B:  b'F1'(2) + ver(1) + depth uint32 LE(4) + n_ascans uint16 LE(2) + reserved(2)
      payload:     float16 LE [depth × n_ascans]  señal de decorrelación OCTA
                   rango típico 1.5–50000, sin unidades lineales.

    Algoritmo:
      Para cada A-chunk: proyección MIP de log1p(frame) sobre eje axial → 1D de n_ascans.
      Apilar proyecciones de todos los A-chunks → imagen (n_bscans, n_ascans).
      Normalizar al percentil [p_low, p_high] → uint8.

    Args:
        data:            Bytes raw del archivo .opt.
        chunks:          Diccionario de chunks parseados.
        percentile_low:  Percentil bajo para normalización (defecto 5).
        percentile_high: Percentil alto para normalización (defecto 99.5).

    Returns:
        np.ndarray (n_bscans, n_ascans) uint8, o None si no hay A-chunks.
    """
    a_names = sorted(
        [k for k in chunks if len(k) > 1 and k[0] == "A" and k[1:].isdigit()],
        key=lambda x: int(x[1:]),
    )
    if not a_names:
        return None

    projections: list[np.ndarray] = []
    for name in a_names:
        c = chunks[name]
        raw = data[c["offset"] : c["offset"] + c["real_size"]]
        dec = _decompress_block(raw)
        if dec is None or len(dec) < 11:
            continue
        depth = struct.unpack_from("<I", dec, 3)[0]
        n_a = struct.unpack_from("<H", dec, 7)[0]
        n_px = depth * n_a
        if depth == 0 or n_a == 0 or len(dec) < 11 + n_px * 2:
            continue
        frame = np.frombuffer(dec[11 : 11 + n_px * 2], dtype="<f2").reshape(depth, n_a).astype(np.float32)
        projections.append(np.log1p(frame).max(axis=0))  # log-MIP → (n_a,)

    if not projections:
        return None

    enface = np.stack(projections, axis=0)  # (n_bscans, n_a)
    p_lo = float(np.percentile(enface, percentile_low))
    p_hi = float(np.percentile(enface, percentile_high))
    if p_hi <= p_lo:
        return None
    norm = np.clip((enface - p_lo) / (p_hi - p_lo), 0.0, 1.0)
    return (norm * 255).astype(np.uint8)


def extract_bscans(data: bytes, chunks: dict[str, dict]) -> list[np.ndarray]:
    """Extrae todos los B-scans T0…TN en orden numérico."""
    t_chunks = {int(name[1:]): chunks[name] for name in chunks if name.startswith("T") and name[1:].isdigit()}
    bscans = []
    for idx in sorted(t_chunks):
        c = t_chunks[idx]
        raw = data[c["offset"] : c["offset"] + c["real_size"]]
        arr = _decode_bscan(raw)
        if arr is not None:
            bscans.append(arr)
        else:
            logger.warning("B-scan T%d no se pudo decodificar.", idx)
    return bscans


# ── Imágenes en-face (formato I8) ────────────────────────────────────────────


def decode_i8_image(data: bytes, chunks: dict[str, dict], name: str) -> np.ndarray | None:
    """Decodifica un chunk de imagen en-face en formato "I8" del Revo FC130.

    Formato I8 (descomprimido):
        bytes[0:2]  = b'I8'  (magic identifier)
        bytes[2:6]  = uint32 LE  width  (columnas)
        bytes[6:10] = uint32 LE  height (filas)
        bytes[10:]  = width × height bytes uint8, row-major

    Chunks que usan este formato:
        EYE      — SLO posterior (~504×378)
        SLO      — thumbnail SLO (192×128)
        PRV      — preview estructural (320×240)
        FNDSRECO — proyección en-face del cubo OCT (n_ascans × n_bscans)
        FNDSIR   — SLO integrada HR (632×632; ceros si no hay foto externa)
        ANGPRV   — preview OCTA compuesta (320×320, solo scans ANGIO)

    Returns:
        np.ndarray shape (height, width) dtype uint8, o None si no decodificable.
    """
    c = chunks.get(name)
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    if dec is None:
        return None
    if len(dec) < 10 or dec[0:2] != b"I8":
        return None
    width = struct.unpack_from("<I", dec, 2)[0]
    height = struct.unpack_from("<I", dec, 6)[0]
    n_px = width * height
    if n_px == 0 or len(dec) < 10 + n_px:
        return None
    return np.frombuffer(dec[10 : 10 + n_px], dtype=np.uint8).reshape(height, width)


# ── Calidad de señal y trayectoria ───────────────────────────────────────────


def extract_sqi(data: bytes, chunks: dict[str, dict]) -> np.ndarray | None:
    """Extrae el Signal Quality Index por B-scan del chunk TOMOSQI.

    Formato (descomprimido):
        uint32 LE  n_frames
        n_frames × float32 LE  sqi_value  (rango 0–1; típico 0.83–0.91)

    Un valor SQI < 0.5 generalmente indica un B-scan ruidoso o con artefactos
    de parpadeo. Útil para filtrar B-scans al calcular promedios sectoriales.

    Returns:
        np.ndarray shape (n_frames,) dtype float32, o None si chunk ausente.
    """
    c = chunks.get("TOMOSQI")
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    if dec is None or len(dec) < 8:
        return None
    n = struct.unpack_from("<I", dec, 0)[0]
    if n == 0 or len(dec) < 4 + n * 4:
        return None
    return np.frombuffer(dec[4 : 4 + n * 4], dtype="<f4").copy()


def extract_traj(data: bytes, chunks: dict[str, dict]) -> np.ndarray | None:
    """Extrae las posiciones espaciales de cada B-scan desde el chunk TRAJ.

    Formato (descomprimido):
        uint32 LE  n_frames
        n_frames × 4 × float32 LE  [x_start, y, x_end, y]

        x_start = −scan_width_mm / 2  (borde izquierdo del B-scan en mm)
        x_end   = +scan_width_mm / 2  (borde derecho)
        y       = posición del B-scan en el eje lento (de −sw/2 a +sw/2 mm)
                  El signo de y depende de la lateralidad/dirección de escaneo.

    Returns:
        np.ndarray shape (n_frames, 4) dtype float32, columnas [x_start, y, x_end, y],
        o None si chunk ausente o mal formado.
    """
    c = chunks.get("TRAJ")
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    if dec is None or len(dec) < 8:
        return None
    n = struct.unpack_from("<I", dec, 0)[0]
    if n == 0 or len(dec) < 4 + n * 16:
        return None
    return np.frombuffer(dec[4 : 4 + n * 16], dtype="<f4").reshape(n, 4).copy()


# ── Metadatos clínicos ────────────────────────────────────────────────────────


def extract_myopi_json(data: bytes, chunks: dict[str, dict]) -> dict | None:
    """Extrae y parsea el chunk MYOPI (biometría JSON) si existe."""
    c = chunks.get("MYOPI")
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    decompressed = _decompress_block(raw)
    text = decompressed if decompressed else raw
    try:
        # Buscar JSON dentro (puede tener bytes de relleno al inicio)
        start = text.find(b"{")
        end = text.rfind(b"}") + 1
        if start == -1 or end == 0:
            return None
        return json.loads(text[start:end].decode("utf-8", errors="replace"))
    except Exception as e:
        logger.warning("MYOPI JSON no parseable: %s", e)
        return None


def extract_study_uid(data: bytes, chunks: dict[str, dict]) -> str | None:
    """Extrae el StudyInstanceUID del chunk PARAMS si está disponible."""
    c = chunks.get("PARAMS")
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    dec = _decompress_block(raw)
    text = (dec or raw).decode("ascii", errors="replace")
    # El UID DICOM tiene forma 1.2.616.1.113780...
    m = re.search(r"(1\.[\d.]{10,})", text)
    return m.group(1) if m else None


def extract_acquisition_time(data: bytes, chunks: dict[str, dict], study_date: str) -> str:
    """Hora real de la toma (HHMMSS) según SOCT.db, o "" si no se encuentra o es de otro día que ``study_date``."""
    from transducin.revo_native import find_exam_time

    c = chunks.get("PARAMS")
    if not c:
        return ""
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    acquired = find_exam_time(_decompress_block(raw) or raw)
    if acquired is None or acquired.strftime("%Y%m%d") != study_date:
        return ""
    return acquired.strftime("%H%M%S")


def extract_study_datetime(data: bytes, chunks: dict[str, dict]) -> tuple[str, str]:
    """Extrae date (YYYYMMDD) y time (HHMMSS) del StudyInstanceUID en PARAMS.

    El UID embebe la fecha/hora de adquisición como último componente:
      1.2.616.1.113780.{device}.1.{YYYYMMDDHHMMSS}
    Devuelve ("", "") si no se puede extraer.
    """
    uid = extract_study_uid(data, chunks)
    if not uid:
        return "", ""
    last = uid.rsplit(".", 1)[-1]
    if len(last) == 14 and last.isdigit():
        return last[:8], last[8:14]
    return "", ""


# ── Helpers ───────────────────────────────────────────────────────────────────


def _to_dicom_pn(name: str) -> str:
    """Convierte nombre Revo filename → DICOM PN (Apellidos^Nombres)."""
    if not name or "^" in name:
        return name
    if "_" in name:
        parts = name.split("_", 1)
        return f"{parts[0].strip()}^{parts[1].strip()}"
    return name


# ── Construcción DICOM ────────────────────────────────────────────────────────


def build_dicom_oct(
    bscans: list[np.ndarray],
    noel_id: str,
    study_date: str,
    laterality: str,
    patient_name: str = "",
    patient_dob: str = "",
    study_type: str = "",
    patient_sex: str = "",
    study_time: str = "",
    acquisition_time: str = "",
    study_instance_uid: str | None = None,
    study_description: str = "",
    source_file: str = "",
    sqi: np.ndarray | None = None,
    traj: np.ndarray | None = None,
    params_oct: dict | None = None,
    patient_id: str | None = None,
) -> Dataset:
    """Construye un Dataset DICOM OphthalmicTomographyImageStorage multi-frame.

    Args:
        bscans:              Lista de B-scans como arrays (height, width) uint8.
        noel_id:             PatientID formato NOEL.
        study_date:          Fecha del estudio YYYYMMDD.
        laterality:          "R" o "L".
        patient_name:        Nombre del paciente (DICOM PN).
        patient_dob:         Fecha de nacimiento YYYYMMDD.
        study_instance_uid:  StudyInstanceUID (si None se genera uno).
        source_file:         Nombre del archivo .opt de origen (trazabilidad).
        sqi:                 (n_frames,) float32 Signal Quality Index por B-scan.
                             Se almacena como private tag (0009,1011) y su media en (0009,1012).
        traj:                (n_frames, 4) float32 posición [x_start, y, x_end, y] en mm.
                             Se almacena como private tag (0009,1013); spacing en (0009,1014).
        params_oct:          dict de parse_octparams() para añadir tags de resolución espacial.

    Returns:
        Dataset pydicom listo para guardar con save_as().
    """
    if not bscans:
        raise ValueError("No hay B-scans para construir el DICOM.")
    study_type = normalize_study_type(study_type)

    n_frames = len(bscans)
    height, width = bscans[0].shape

    # Normalizar todas las frames al mismo tamaño
    pixel_array = np.stack(
        [b if b.shape == (height, width) else np.zeros((height, width), dtype=np.uint8) for b in bscans],
        axis=0,
    )  # shape: (n_frames, height, width)

    # ── File Meta ──────────────────────────────────────────────────────────────
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = _SOP_OPT
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = RETINAOS_TRANSFER_SYNTAX
    file_meta.ImplementationClassUID = "1.2.3.4.5"

    # ── Dataset principal ──────────────────────────────────────────────────────
    ds = Dataset()
    ds.file_meta = file_meta

    # Identifiers
    ds.SOPClassUID = _SOP_OPT
    ds.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID

    # Patient
    # ADR-026: patient_id (si se da) es el PatientID efectivo; noel_id queda solo como
    # alias para el respaldo de PatientName y la fecha de nacimiento.
    ds.PatientID = noel_id if patient_id is None else patient_id
    ds.PatientName = _to_dicom_pn(patient_name) if patient_name else noel_id
    ds.PatientBirthDate = patient_dob or dob_from_noel(noel_id)
    ds.PatientSex = patient_sex or ""

    # Study
    ds.StudyInstanceUID = study_instance_uid or generate_uid()
    ds.StudyDate = study_date
    ds.StudyTime = study_time
    ds.StudyID = ""
    ds.AccessionNumber = ""
    ds.StudyDescription = study_description or study_description_label(study_type, laterality)
    ds.ReferringPhysicianName = ""

    # Series
    ds.SeriesInstanceUID = generate_uid()
    ds.SeriesNumber = 1
    _lat_str = "OD" if laterality == "R" else "OS"
    _type_lbl = study_type.replace("_", " ").title() if study_type and study_type != "unknown" else "OCT"
    if study_type == "wide_3d":
        _type_lbl = "Widefield 3D"  # nombre del protocolo en el Revo («Widefield 3D / Photo», 12 mm)
    ds.SeriesDescription = f"Revo FC130 {_type_lbl} {_lat_str}"
    ds.SeriesDate = study_date
    ds.SeriesTime = acquisition_time or study_time
    ds.Modality = "OPT"
    ds.ProtocolName = protocol_name(study_type)  # nunca vacío: Gass clasifica por este campo
    ds.BodyPartExamined = "EYE ANTERIOR SEGMENT" if study_type in ("anterior", "anterior_segment") else "EYE"

    from pydicom.dataset import Dataset as DicomDataset
    from pydicom.sequence import Sequence as DicomSequence

    _anat = DicomDataset()
    if study_type in ("anterior", "anterior_segment"):
        _anat.CodeValue = "T-AA700"
        _anat.CodingSchemeDesignator = "SRT"
        _anat.CodeMeaning = "Anterior segment of eye"
    else:
        _anat.CodeValue = "T-AA610"
        _anat.CodingSchemeDesignator = "SRT"
        _anat.CodeMeaning = "Retina"
    ds.AnatomicRegionSequence = DicomSequence([_anat])

    # Instance
    ds.InstanceNumber = 1
    ds.AcquisitionDate = study_date
    ds.AcquisitionTime = acquisition_time or study_time
    ds.ContentDate = study_date
    ds.ContentTime = acquisition_time or study_time

    # Equipment
    ds.Manufacturer = MANUFACTURER_OPTOPOL
    ds.ManufacturerModelName = MODEL_REVO
    ds.SoftwareVersions = "Transducin"

    # Image — OphthalmicTomographyImageStorage requiere estos tags
    ds.Laterality = laterality
    ds.ImageLaterality = laterality
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows = height
    ds.Columns = width
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0  # unsigned
    ds.NumberOfFrames = n_frames

    # Window óptimo desde percentiles del pixel data real
    flat = pixel_array.ravel().astype(float)
    p2, p98 = float(np.percentile(flat, 2)), float(np.percentile(flat, 98))
    ds.WindowCenter = round((p2 + p98) / 2)
    ds.WindowWidth = max(1, round(p98 - p2))

    # Pixel data
    ds.PixelData = pixel_array.tobytes()

    # Tag privado de trazabilidad Transducin
    if source_file:
        ds.add_new((0x0009, 0x0010), "LO", MANUFACTURER)
        ds.add_new((0x0009, 0x1010), "LO", source_ref(source_file))

    # ── Tags de resolución espacial (estándar OphthalmicTomography) ───────────
    if params_oct:
        ds.add_new((0x0022, 0x0035), "FL", float(params_oct.get("axial_um", _DEFAULT_AXIAL_UM_PX)))
        ds.add_new((0x0022, 0x0037), "FL", float(params_oct.get("lateral_um", 15.0)))
        ds.add_new((0x0022, 0x0039), "CS", "HORIZONTAL")
        axial_mm = params_oct.get("axial_um", _DEFAULT_AXIAL_UM_PX) / 1000.0
        lateral_mm = params_oct.get("lateral_um", 15.0) / 1000.0
        ds.PixelSpacing = [axial_mm, lateral_mm]

    # ── SQI (Signal Quality Index) ─────────────────────────────────────────────
    # (0009,1011) OB  raw float32 array por B-scan
    # (0009,1012) DS  SQI medio del cubo
    if sqi is not None and len(sqi) == n_frames:
        ds.add_new((0x0009, 0x1011), "OB", sqi.astype("<f4").tobytes())
        ds.add_new((0x0009, 0x1012), "DS", f"{float(sqi.mean()):.4f}")

    # ── TRAJ (posiciones B-scan en mm) ─────────────────────────────────────────
    # (0009,1013) OB  raw float32[n_frames, 4] [x_start, y, x_end, y]
    # (0009,1014) DS  espaciado entre B-scans (|Δy| mm) — útil para reconstrucción 3D
    if traj is not None and traj.shape[0] == n_frames:
        ds.add_new((0x0009, 0x1013), "OB", traj.astype("<f4").tobytes())
        if traj.shape[0] >= 2:
            spacing_mm = float(np.abs(traj[1, 1] - traj[0, 1]))
            ds.add_new((0x0009, 0x1014), "DS", f"{spacing_mm:.6f}")

    return ds


# ── API pública ───────────────────────────────────────────────────────────────


def _resize_enface_aspect(image: np.ndarray, n_bscans: int, n_ascans: int) -> np.ndarray:
    """Resize en-face image to correct aspect ratio (square for equal-extent scans).

    The FNDSRECO en-face is (n_bscans, n_ascans) which is typically very
    non-square (e.g. 168x1024) even though the scan area is square (10x10mm).
    This resamples the slow axis (rows) to match the fast axis pixel count
    using nearest-neighbor interpolation to avoid blurring.

    Only resizes if the aspect ratio is > 2:1; otherwise returns unchanged.
    """
    h, w = image.shape
    if h == 0 or w == 0:
        return image
    ratio = w / h
    if ratio <= 2.0:
        return image  # already reasonable

    # Target: same number of rows as columns (square scan area)
    new_h = w
    # Nearest-neighbor resize using numpy (no PIL dependency)
    row_indices = np.linspace(0, h - 1, new_h).astype(int)
    resized = image[row_indices, :]
    logger.debug("En-face resize: (%d, %d) -> (%d, %d)", h, w, new_h, w)
    return resized


def build_dicom_enface(
    image: np.ndarray,
    noel_id: str,
    study_date: str,
    laterality: str,
    image_type: str = "SLO",
    patient_name: str = "",
    patient_dob: str = "",
    patient_sex: str = "",
    study_type: str = "",
    study_time: str = "",
    acquisition_time: str = "",
    study_instance_uid: str | None = None,
    study_description: str = "",
    source_file: str = "",
    pixel_spacing: list[float] | None = None,
    patient_id: str | None = None,
) -> Dataset:
    """Construye un Dataset DICOM OphthalmicPhotography8BitImageStorage de un frame.

    Usado para imágenes en-face del Revo FC130: SLO (EYE), proyección OCT
    (FNDSRECO), y preview OCTA (ANGPRV).

    Args:
        image:              Array (height, width) uint8.
        noel_id:            PatientID formato NOEL.
        study_date:         Fecha del estudio YYYYMMDD.
        laterality:         "R" o "L".
        image_type:         "SLO" | "FNDSRECO" | "ANGPRV" — afecta SeriesDescription.
        patient_name:       Nombre del paciente (DICOM PN).
        patient_dob:        Fecha de nacimiento YYYYMMDD.
        study_instance_uid: StudyInstanceUID (si None se genera uno).
        source_file:        Nombre del archivo .opt de origen (trazabilidad).

    Returns:
        Dataset pydicom listo para guardar con save_as().
    """
    from transducin.dicom_config import SOP_FUNDUS_PHOTO

    if image.ndim != 2:
        raise ValueError(f"build_dicom_enface espera array 2D, recibió shape={image.shape}")
    study_type = normalize_study_type(study_type)

    height, width = image.shape

    sop_uid = generate_uid()
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = SOP_FUNDUS_PHOTO
    file_meta.MediaStorageSOPInstanceUID = sop_uid
    file_meta.TransferSyntaxUID = RETINAOS_TRANSFER_SYNTAX
    file_meta.ImplementationClassUID = "1.2.3.4.5"

    ds = Dataset()
    ds.file_meta = file_meta
    ds.SOPClassUID = SOP_FUNDUS_PHOTO
    ds.SOPInstanceUID = sop_uid

    # ADR-026: patient_id (si se da) es el PatientID efectivo; noel_id queda solo como
    # alias para el respaldo de PatientName y la fecha de nacimiento.
    ds.PatientID = noel_id if patient_id is None else patient_id
    ds.PatientName = _to_dicom_pn(patient_name) if patient_name else noel_id
    ds.PatientBirthDate = patient_dob or dob_from_noel(noel_id)
    ds.PatientSex = patient_sex or ""

    ds.StudyInstanceUID = study_instance_uid or generate_uid()
    ds.StudyDate = study_date
    ds.StudyTime = study_time
    ds.StudyID = ""
    ds.AccessionNumber = ""
    ds.StudyDescription = study_description or study_description_label(study_type, laterality)
    ds.ReferringPhysicianName = ""

    lat_str = "OD" if laterality == "R" else "OS"
    desc_map = {
        "SLO": f"Revo FC130 {'Anterior ' if study_type in ('anterior', 'anterior_segment') else ''}SLO {lat_str}",
        "FNDSRECO": f"Revo FC130 OCT En-Face Projection {lat_str}",
        "ANGPRV": f"Revo FC130 OCTA En-Face Preview {lat_str}",
        "FNDSIR": f"Revo FC130 SLO integrado (FNDSIR, escala aprox.) {lat_str}",
    }
    ds.SeriesInstanceUID = generate_uid()
    ds.SeriesNumber = 2
    ds.SeriesDescription = desc_map.get(image_type, f"Revo FC130 {image_type} {lat_str}")
    ds.SeriesDate = study_date
    ds.SeriesTime = acquisition_time or study_time
    ds.Modality = "OP"  # Ophthalmic Photography
    ds.ProtocolName = protocol_name(study_type)  # nunca vacío: Gass clasifica por este campo
    ds.BodyPartExamined = "EYE ANTERIOR SEGMENT" if study_type in ("anterior", "anterior_segment") else "EYE"

    from pydicom.dataset import Dataset as DicomDataset
    from pydicom.sequence import Sequence as DicomSequence

    _anat = DicomDataset()
    if study_type in ("anterior", "anterior_segment"):
        _anat.CodeValue = "T-AA700"
        _anat.CodingSchemeDesignator = "SRT"
        _anat.CodeMeaning = "Anterior segment of eye"
    else:
        _anat.CodeValue = "T-AA610"
        _anat.CodingSchemeDesignator = "SRT"
        _anat.CodeMeaning = "Retina"
    ds.AnatomicRegionSequence = DicomSequence([_anat])

    ds.InstanceNumber = 1
    ds.AcquisitionDate = study_date
    ds.AcquisitionTime = acquisition_time or study_time
    ds.ContentDate = study_date
    ds.ContentTime = acquisition_time or study_time

    ds.Manufacturer = MANUFACTURER_OPTOPOL
    ds.ManufacturerModelName = MODEL_REVO
    ds.SoftwareVersions = "Transducin"

    ds.Laterality = laterality
    ds.ImageLaterality = laterality
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows = height
    ds.Columns = width
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0

    if pixel_spacing is not None:
        ds.PixelSpacing = pixel_spacing

    if source_file:
        file_meta.SourceApplicationEntityTitle = "TRANSDUCIN"
        ds.ImageComments = f"Source: {source_ref(source_file)} [{image_type}]"

    ds.PixelData = image.tobytes()
    return ds


def read_opt(filepath: str | Path) -> dict:
    """Lee un archivo .opt Revo FC130 y retorna sus contenidos.

    Raises:
        FileNotFoundError: si el archivo no existe.
        ValueError: si el magic de 4 bytes no corresponde a un .opt Revo válido.

    Returns:
        dict con las siguientes claves:

        Metadatos del estudio:
          "study_uid"  (str | None)   — StudyInstanceUID extraído del chunk PARAMS.
          "n_frames"   (int)          — Número de B-scans decodificados.
          "shape"      (tuple[int,int]) — (height, width) en píxeles del primer B-scan,
                                         o (0, 0) si no hay B-scans.
          "params"     (dict)         — Parámetros OCTPARAMS: axial_um, lateral_um,
                                        scan_width_mm, n_bscans, n_ascans, depth_px.
          "myopi"      (dict | None)  — JSON de biometría del chunk MYOPI (solo BMETR):
                                        al, cct, k1, k2.

        Arrays de imagen:
          "bscans"     (list[np.ndarray]) — B-scans estructurales (height×width, uint8).
          "eye"        (np.ndarray | None) — Imagen SLO posterior chunk EYE (~504×378 uint8).
          "fndsreco"   (np.ndarray | None) — Proyección en-face OCT chunk FNDSRECO
                                             (n_ascans×n_bscans uint8).
          "angprv"     (np.ndarray | None) — Preview OCTA compuesto chunk ANGPRV
                                             (320×320 uint8, solo scans ANGIO).
          "octa_enface" (np.ndarray | None) — OCTA en-face MIP log desde chunks A0…AN
                                              (n_bscans×n_ascans uint8, solo ANGIO).

        Mediciones clínicas (None si el chunk de segmentación no está disponible):
          "cmt_um"     (float | None)         — CMT en µm (BM−ILM, círculo central 1mm).
          "etdrs"      (ETDRSGrid | None)      — ETDRS 9 sectores en µm.
          "rnfl"       (RNFLSectors | None)    — mRNFL macular sectores S/I/N/T en µm.
          "gcl_ipl"    (RNFLSectors | None)    — mGCIPL sectores S/I/N/T en µm.
          "cdr"        (float | None)          — C/D ratio desde ILM + DMARKERS.

        Arrays de calidad y posición:
          "sqi"        (np.ndarray | None) — SQI por B-scan (n_frames,) float32, rango 0–1.
          "traj"       (np.ndarray | None) — Posiciones espaciales B-scan (n_frames×4) float32
                                             [x_start, y, x_end, y] en mm.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(filepath)

    data = filepath.read_bytes()
    if not data.startswith(_OPT_MAGIC):
        raise ValueError(f"No es un archivo .opt Revo válido (magic incorrecto): {filepath.name}")

    chunks = parse_opt_chunks(data)
    bscans = extract_bscans(data, chunks)
    myopi = extract_myopi_json(data, chunks)
    uid = extract_study_uid(data, chunks)
    params = parse_octparams(data, chunks)

    # Calidad de señal y posiciones espaciales
    sqi = extract_sqi(data, chunks)
    traj = extract_traj(data, chunks)

    # Capas de segmentación
    nfl = extract_layer(data, chunks, "NFL")
    bm = _extract_layer_with_fallback(data, chunks, "BM", "BOTTOM")
    top = extract_layer(data, chunks, "TOP")  # ILM — necesaria para C/D
    all_layers = extract_all_layers(data, chunks)

    # Métricas con filtrado SQI (laterality se aplica en opt_extractor con el valor correcto)
    # CMT y ETDRS = grosor retinal total (BM − TOP/ILM). mRNFL macular = (NFL − TOP).
    # Escaneo ancho con disco: el centro del volumen no es la fóvea. Se busca la foseta; sin evidencia
    # de ella no se calcula nada (ni CMT ni sectores) en vez de medir en un sitio equivocado.
    wide_with_disc = (params.get("scan_width_mm") or 0) >= _WIDE_SCAN_MM and scan_includes_disc(data, chunks)
    fovea = None
    if wide_with_disc:
        fovea = detect_fovea(
            top, extract_layer(data, chunks, "ISOS"), params, extract_disc_center(data, chunks, params)
        )
    elif (params.get("scan_width_mm") or 0) >= 6.0 and not scan_includes_disc(data, chunks):
        # Volumen 3D macular sin disco: el reporte del fabricante mide en la foseta, no en el centro del volumen (ADR-033).
        fovea = find_foveal_pit(top, bm, params, sqi=sqi)
    off_center = wide_with_disc and fovea is None
    center = (fovea["b"], fovea["a"]) if fovea else None
    cmt_um = None if off_center else compute_cmt(top, bm, params, sqi=sqi, center=center)

    # Diagnóstico cuando CMT es None — ayuda a distinguir patología vs bug de pipeline.
    # Valores: "layer_missing" | "bottom_zero" | "sqi_low" | "dims_unknown"
    cmt_failure_reason: str | None = None
    if off_center:
        cmt_failure_reason = "fovea_not_centered"
    elif cmt_um is None:
        import numpy as _np

        if top is None or bm is None:
            cmt_failure_reason = "layer_missing"
        elif bm is not None and _np.all(bm == 0):
            cmt_failure_reason = "bottom_zero"  # drusen masivos, fibrosis sub-RPE
        elif sqi is not None and _np.all(sqi < _SQI_MIN_QUALITY):
            cmt_failure_reason = "sqi_low"
        elif params is None:
            cmt_failure_reason = "dims_unknown"
        else:
            cmt_failure_reason = "bottom_zero"  # caso más frecuente si llegamos aquí
    if off_center:
        logger.warning(
            "Revo: escaneo ancho con disco; CMT, ETDRS y sectores maculares no se calculan (centro != fóvea)."
        )
        etdrs = rnfl = gcl_ipl = None
    else:
        etdrs = compute_etdrs(top, bm, params, sqi=sqi, center=center)
        # Contornos del Revo: NFL = borde NFL/GCL, IPL = borde IPL/INL (ver _REVO_LAYER_ORDER).
        # Antes se usaban GCL − NFL (capa ganglionar sola) e INL − GCL (IPL+INL): capas equivocadas.
        ipl = extract_layer(data, chunks, "IPL")
        rnfl = compute_rnfl_sectors(top, nfl, params, sqi=sqi, center=center)
        gcl_ipl = compute_gcl_ipl(nfl, ipl, params, sqi=sqi, center=center)

    # C/D ratio desde ILM morfología + bordes de disco DMARKERS
    cdr = compute_cup_disc_ratio(top, data, chunks, params)

    # Imágenes en-face I8
    eye = decode_i8_image(data, chunks, "EYE")  # SLO alta resolución
    fndsrec = decode_i8_image(data, chunks, "FNDSRECO")  # Proyección en-face OCT
    fndsir = decode_i8_image(data, chunks, "FNDSIR")  # SLO integrado (632×632); ceros si no hay imagen
    if fndsir is not None and not _has_image_content(fndsir):
        fndsir = None
    angprv = decode_i8_image(data, chunks, "ANGPRV")  # Preview OCTA compuesto (solo ANGIO)

    # OCTA en-face MIP desde chunks A0…AN (float16 decorrelación, solo ANGIO)
    octa_ef = compute_octa_enface(data, chunks)

    sqi_str = f"mean={sqi.mean():.3f} n={len(sqi)}" if sqi is not None else "absent"
    shape = bscans[0].shape if bscans else (0, 0)
    logger.info(
        "read_opt: %s — %d B-scans %dx%d, CMT=%s µm, SQI=%s, C/D=%s, "
        "myopi=%s uid=%s EYE=%s FNDSRECO=%s ANGPRV=%s OCTA_MIP=%s",
        filepath.name,
        len(bscans),
        shape[1],
        shape[0],
        f"{cmt_um:.1f}" if cmt_um else "N/A",
        sqi_str,
        f"{cdr:.2f}" if cdr is not None else "N/A",
        "presente" if myopi else "ausente",
        uid,
        f"{eye.shape}" if eye is not None else "absent",
        f"{fndsrec.shape}" if fndsrec is not None else "absent",
        f"{angprv.shape}" if angprv is not None else "absent",
        f"{octa_ef.shape}" if octa_ef is not None else "absent",
    )
    return {
        "bscans": bscans,
        "myopi": myopi,
        "study_uid": uid,
        "n_frames": len(bscans),
        "shape": shape,
        "cmt_um": cmt_um,
        "cmt_failure_reason": cmt_failure_reason,
        "etdrs": etdrs,
        "rnfl": rnfl,
        "gcl_ipl": gcl_ipl,
        "cdr": cdr,
        "sqi": sqi,
        "traj": traj,
        "params": params,
        "eye": eye,
        "fndsir": fndsir,  # imagen integrada 632×632 si trae contenido (no se sabe aún si es retiniana)
        "fndsreco": fndsrec,
        "angprv": angprv,
        "octa_enface": octa_ef,  # float16 log-MIP en-face OCTA (solo ANGIO)
        "fovea": fovea,  # estimación geométrica en escaneos anchos con disco (o None)
        "layers": all_layers,  # contornos crudos {chunk: (n_frames, n_ascans)}; ver layers_for_dicom
    }


def _attach_revo_layers(ds, result: dict, n_written: int, n_decoded: int) -> bool:
    """Añade el bloque de capas (ADR-028) al DICOM OCT de Revo si es coherente con los B-scans escritos."""
    from transducin.layer_contours import attach_layers, encode_layers

    if n_written != n_decoded:  # se descartaron cuadros degenerados: los cortes ya no corresponden
        return False
    prepared = layers_for_dicom(result.get("layers"), n_written, int(ds.Rows))
    if prepared is None:
        if result.get("layers"):
            logger.warning("Revo: contornos de capa no coherentes con los B-scans; no se incluyen en el DICOM.")
        return False
    contours, labels, note = prepared
    return attach_layers(ds, encode_layers(contours, n_written, labels, note))


def _attach_revo_fovea(ds, result: dict, n_written: int, n_decoded: int) -> bool:
    """Guarda en el DICOM OCT dónde se midió el CMT/ETDRS cuando no fue el centro del volumen."""
    from transducin.layer_contours import attach_fovea

    fovea = result.get("fovea")
    params = result.get("params") or {}
    n_b, n_a = params.get("n_bscans"), params.get("n_ascans")
    if not fovea or not n_b or not n_a or n_written != n_decoded:
        return False
    attach_fovea(
        ds,
        (fovea["b"] + 0.5) / n_b,
        (fovea["a"] + 0.5) / n_a,
        fovea.get("method", "geometric_estimate"),
        fovea.get("depth_um"),
    )
    return True


def _has_image_content(img: np.ndarray, min_fraction: float = 0.2, min_std: float = 5.0) -> bool:
    """False si la imagen es todo ceros o plana (marcador de posición), True si parece una imagen real."""
    nz = img[img > 0]
    return nz.size >= min_fraction * img.size and float(nz.astype(float).std()) >= min_std


def opt_to_dicom(
    filepath: str | Path,
    output_dir: str | Path,
    noel_id: str,
    study_date: str,
    laterality: str,
    patient_name: str = "",
    patient_dob: str = "",
    patient_sex: str = "",
    study_type: str = "",
    study_description: str = "",
    study_time: str = "",
    patient_id: str | None = None,
) -> list[Path]:
    """Convierte un .opt Revo a DICOM(s).

    Genera los DICOM disponibles según los chunks presentes en el .opt:
      - <stem>_OCT.dcm       — OphthalmicTomographyImageStorage (B-scans), si hay frames válidos
      - <stem>_SLO.dcm       — OphthalmicPhotography8Bit (chunk EYE), si disponible (todos los tipos)
      - <stem>_ENFACE.dcm    — OphthalmicPhotography8Bit (proyección FNDSRECO), si disponible
      - <stem>_ANGPRV.dcm    — OphthalmicPhotography8Bit (preview ANGPRV), si disponible
      - <stem>_OCTA_MIP.dcm  — OphthalmicPhotography8Bit (MIP decorrelación A0…AN), si disponible

    Args:
        filepath:     Ruta al archivo .opt.
        output_dir:   Directorio donde se guardarán los .dcm.
        noel_id:      PatientID formato NOEL (ej. JAHJ19870831).
        study_date:   Fecha del estudio YYYYMMDD.
        laterality:   "R" (OD) o "L" (OS).
        patient_name: Nombre en formato DICOM PN (opcional).
        patient_dob:  Fecha de nacimiento YYYYMMDD (opcional; se deriva de noel_id si vacío).
        study_type:   Tipo de estudio ("macular", "optic_nerve", etc.) para StudyDescription.
        patient_id:   PatientID efectivo (ADR-026). None o "" = usar noel_id, como siempre.
                      Si se da, se escribe tal cual, noel_id queda solo como alias para
                      PatientName y fecha de nacimiento, y no se infiere nada del nombre
                      de archivo.

    Returns:
        Lista de Paths a los .dcm generados (todos los tipos de imagen del scan).
    """
    filepath = Path(filepath)
    _stem_m = re.match(r"^([A-Z]{4})(\d{8})_", filepath.stem)
    if _stem_m:
        if not noel_id and not patient_id:
            noel_id = _stem_m.group(1) + _stem_m.group(2)
        if not patient_dob and not patient_id:
            patient_dob = _stem_m.group(2)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    result = read_opt(filepath)
    stem = filepath.stem.replace(" ", "_")
    uid = result["study_uid"]

    # When study_date/time are not provided by the caller, extract them from the
    # StudyInstanceUID embedded in PARAMS (format: ...1.YYYYMMDDHHMMSS).
    if not study_date or not study_time:
        raw_bytes = filepath.read_bytes()
        _chunks = parse_opt_chunks(raw_bytes)
        _d, _t = extract_study_datetime(raw_bytes, _chunks)
        if not study_date:
            study_date = _d
        if not study_time:
            study_time = _t

    # StudyTime es la hora de la visita; SeriesTime/AcquisitionTime/ContentTime, la de esta toma (SOCT.db).
    raw_bytes = filepath.read_bytes()
    acquisition_time = extract_acquisition_time(raw_bytes, parse_opt_chunks(raw_bytes), study_date)

    common = {
        "noel_id": noel_id,
        "patient_id": patient_id or None,
        "study_date": study_date,
        "study_time": study_time,
        "acquisition_time": acquisition_time,
        "laterality": laterality,
        "patient_name": patient_name,
        "patient_dob": patient_dob or dob_from_noel(noel_id),
        "patient_sex": patient_sex,
        "study_type": study_type,
        "study_instance_uid": uid,
        "study_description": study_description,
        "source_file": filepath.name,
    }

    generated: list[Path] = []
    from pydicom.uid import generate_uid as _gen_uid

    from transducin.layer_contours import attach_acquisition_id

    acquisition_id = _gen_uid()[-40:]  # LO ≤ 64; común a todos los DICOM de este archivo

    # ── OCT cube (B-scans) ────────────────────────────────────────────────────
    # Filter out degenerate placeholder frames (e.g. fundus .opt T0 = 1×1 px)
    valid_bscans = [b for b in result["bscans"] if min(b.shape) > 1]
    if valid_bscans:
        ds = build_dicom_oct(
            bscans=valid_bscans,
            sqi=result.get("sqi"),
            traj=result.get("traj"),
            params_oct=result.get("params"),
            **common,
        )
        _attach_revo_layers(ds, result, len(valid_bscans), len(result["bscans"]))
        _attach_revo_fovea(ds, result, len(valid_bscans), len(result["bscans"]))
        attach_acquisition_id(ds, acquisition_id)
        out = output_dir / f"{stem}_OCT.dcm"
        ds.save_as(str(out), write_like_original=False)
        h, w = valid_bscans[0].shape
        logger.info("DICOM OCT: %s (%d frames %dx%d)", out.name, len(valid_bscans), w, h)
        generated.append(out)
    else:
        logger.info("opt_to_dicom: sin B-scans válidos en %s", filepath.name)

    # ── En-face SLO (EYE chunk) ───────────────────────────────────────────────
    if result.get("eye") is not None:
        ds_slo = build_dicom_enface(image=result["eye"], image_type="SLO", **common)
        attach_acquisition_id(ds_slo, acquisition_id)
        out_slo = output_dir / f"{stem}_SLO.dcm"
        ds_slo.save_as(str(out_slo), write_like_original=False)
        logger.info("DICOM SLO: %s %s", out_slo.name, result["eye"].shape)
        generated.append(out_slo)

    # ── SLO integrado (FNDSIR): 632×632, círculo; solo si trae contenido ────────
    if result.get("fndsir") is not None:
        # Escala APROXIMADA: se supone que el campo de FNDSIR es el ancho del escaneo (≲ 0.3 mm de desfase del disco
        # en dos archivos). No está validado contra el equipo; la descripción lo dice.
        scan_mm = (result.get("params") or {}).get("scan_width_mm")
        sir_ps = [scan_mm / result["fndsir"].shape[0]] * 2 if scan_mm else None
        ds_sir = build_dicom_enface(image=result["fndsir"], image_type="FNDSIR", pixel_spacing=sir_ps, **common)
        attach_acquisition_id(ds_sir, acquisition_id)
        out_sir = output_dir / f"{stem}_FNDSIR.dcm"
        ds_sir.save_as(str(out_sir), write_like_original=False)
        logger.info("DICOM FNDSIR: %s %s", out_sir.name, result["fndsir"].shape)
        generated.append(out_sir)

    # ── En-face OCT projection (FNDSRECO chunk) ───────────────────────────────
    if result.get("fndsreco") is not None:
        enface_raw = result["fndsreco"]
        params = result.get("params", {})
        n_b = params.get("n_bscans", enface_raw.shape[0])
        n_a = params.get("n_ascans", enface_raw.shape[1])
        enface_sq = _resize_enface_aspect(enface_raw, n_b, n_a)

        # PixelSpacing after resize (both axes now same physical extent)
        scan_mm = params.get("scan_width_mm", 10.0)
        ef_ps = [scan_mm / enface_sq.shape[0], scan_mm / enface_sq.shape[1]]

        ds_ef = build_dicom_enface(image=enface_sq, image_type="FNDSRECO", pixel_spacing=ef_ps, **common)
        attach_acquisition_id(ds_ef, acquisition_id)
        out_ef = output_dir / f"{stem}_ENFACE.dcm"
        ds_ef.save_as(str(out_ef), write_like_original=False)
        logger.info("DICOM ENFACE: %s %s (resized from %s)", out_ef.name, enface_sq.shape, enface_raw.shape)
        generated.append(out_ef)

    # ── ANGIO preview (ANGPRV chunk) ──────────────────────────────────────────
    if result.get("angprv") is not None:
        ds_ang = build_dicom_enface(image=result["angprv"], image_type="ANGPRV", **common)
        attach_acquisition_id(ds_ang, acquisition_id)
        out_ang = output_dir / f"{stem}_ANGPRV.dcm"
        ds_ang.save_as(str(out_ang), write_like_original=False)
        logger.info("DICOM ANGPRV: %s %s", out_ang.name, result["angprv"].shape)
        generated.append(out_ang)

    # ── OCTA en-face MIP (desde chunks A0...AN, float16 decorrelacion) ────────
    if result.get("octa_enface") is not None:
        octa_raw = result["octa_enface"]
        _p = result.get("params") or {}
        _n_b = _p.get("n_bscans", octa_raw.shape[0])
        _n_a = _p.get("n_ascans", octa_raw.shape[1])
        _scan_mm = _p.get("scan_width_mm", 3.0)
        octa_sq = _resize_enface_aspect(octa_raw, _n_b, _n_a)
        octa_ps = [_scan_mm / octa_sq.shape[0], _scan_mm / octa_sq.shape[1]]
        ds_octa = build_dicom_enface(image=octa_sq, image_type="OCTA_MIP", pixel_spacing=octa_ps, **common)
        attach_acquisition_id(ds_octa, acquisition_id)
        out_octa = output_dir / f"{stem}_OCTA_MIP.dcm"
        ds_octa.save_as(str(out_octa), write_like_original=False)
        logger.info("DICOM OCTA_MIP: %s %s (resized from %s)", out_octa.name, octa_sq.shape, octa_raw.shape)
        generated.append(out_octa)

    if not generated:
        raise ValueError(f"No se generó ningún DICOM desde {filepath.name} — sin B-scans ni imágenes en-face")

    return generated


# ── CLI ───────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(description="Convierte .opt Revo FC130 → DICOM OphthalmicTomographyImageStorage")
    parser.add_argument("opt_file", help="Archivo .opt de entrada")
    parser.add_argument("-o", "--output", default="Output", help="Directorio de salida")
    parser.add_argument("--noel", default="", help="PatientID NOEL (ej. JAHJ19870831)")
    parser.add_argument("--date", default="", help="StudyDate YYYYMMDD")
    parser.add_argument("--lat", default="", help="Lateralidad: R (OD) o L (OS)")
    parser.add_argument("--name", default="", help="PatientName DICOM PN")
    parser.add_argument("--dob", default="", help="PatientBirthDate YYYYMMDD")
    parser.add_argument("--info", action="store_true", help="Solo mostrar info, no convertir")
    args = parser.parse_args()

    import logging as _log

    _log.basicConfig(level=_log.INFO)

    result = read_opt(args.opt_file)
    shape = result["shape"]
    myopi = result["myopi"]

    print(f"\n  Archivo : {Path(args.opt_file).name}")
    print(f"  B-scans : {result['n_frames']}  ({shape[1]}×{shape[0]} px uint8 cada uno)")
    print(f"  StudyUID: {result['study_uid'] or '(no disponible)'}")
    if myopi:
        lp = myopi.get("leftOriginalParams", {}).get("biometry", {})
        rp = myopi.get("rightOriginalParams", {}).get("biometry", {})
        print(f"  AL OD   : {rp.get('al', 'N/A'):.3f} mm" if rp.get("al") else "  AL OD   : N/A")
        print(f"  AL OS   : {lp.get('al', 'N/A'):.3f} mm" if lp.get("al") else "  AL OS   : N/A")
        print(f"  CCT OD  : {rp.get('cct', 0) * 1000:.0f} μm" if rp.get("cct") else "  CCT OD  : N/A")
        print(f"  CCT OS  : {lp.get('cct', 0) * 1000:.0f} μm" if lp.get("cct") else "  CCT OS  : N/A")

    if args.info:
        return

    # Inferir parámetros desde el filename si no se pasaron
    filepath = Path(args.opt_file)
    noel_id = args.noel
    date = args.date
    lat = args.lat

    if not noel_id or not date or not lat:
        try:
            from transducin.opt_extractor import extract_from_opt

            cd = extract_from_opt(filepath)
            noel_id = noel_id or cd.noel_id or ""
            date = date or cd.study_date or ""
            lat = lat or cd.laterality or ""
        except Exception:
            pass

    if not noel_id:
        print("\n  ERROR: se requiere --noel (PatientID NOEL). Usa --info para solo ver datos.")
        return

    outs = opt_to_dicom(filepath, args.output, noel_id, date, lat, patient_name=args.name, patient_dob=args.dob)
    for p in outs:
        print(f"\n  DICOM guardado: {p}")


# ── TESTS ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        main()
        sys.exit()

    import logging as _log

    _log.basicConfig(level=_log.WARNING)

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

    def check_true(label, condition, detail=""):
        global errors
        ok = bool(condition)
        print(
            f"  {'✓' if ok else '✗'} [{G + 'PASS' + E if ok else R + 'FAIL' + E}] {label}"
            + (f": {detail}" if detail else "")
        )
        if not ok:
            errors += 1

    print("\n══ revo_opt_reader — tests con archivos reales ══")

    import glob as _glob
    import tempfile

    opt_files = _glob.glob("input/REVO/**/processed/*.opt", recursive=True) + _glob.glob(
        "input/REVO/**/*.opt", recursive=True
    )
    oct_files = [f for f in opt_files if "_OCT." in f]
    bmetr_files = [f for f in opt_files if "_BMETR." in f]

    if not oct_files:
        print("  [SKIP] No se encontraron archivos OCT .opt para tests")
        sys.exit(0)

    # ── Test 1: parse_opt_chunks ──────────────────────────────────────────────
    print("\n  [OCT]", oct_files[0].split("/")[-1])
    data = Path(oct_files[0]).read_bytes()
    chunks = parse_opt_chunks(data)
    t_names = [k for k in chunks if k.startswith("T") and k[1:].isdigit()]
    check_true("chunks T encontrados (≥1)", len(t_names) >= 1, f"{len(t_names)} chunks T")
    check_true("chunk PARAMS presente", "PARAMS" in chunks)

    # ── Test 2: extract_bscans ────────────────────────────────────────────────
    bscans = extract_bscans(data, chunks)
    check_true("bscans extraídos (≥1)", len(bscans) >= 1, f"{len(bscans)} B-scans")
    if bscans:
        h, w = bscans[0].shape
        check_true("B-scan tiene dimensiones válidas", w > 0 and h > 0, f"{w}×{h} px")
        check_true("B-scan dtype uint8", bscans[0].dtype == np.uint8)
        check_true("B-scan tiene píxeles no nulos", bscans[0].max() > 0)

    # ── Test 3: opt_to_dicom (archivo OCT) ───────────────────────────────────
    with tempfile.TemporaryDirectory() as tmp:
        from transducin.opt_extractor import extract_from_opt

        cd = extract_from_opt(oct_files[0])
        noel = cd.noel_id or "GHSI20000101"
        try:
            outs = opt_to_dicom(oct_files[0], tmp, noel, cd.study_date or "20000101", cd.laterality or "L")
            out = outs[0]  # primer DICOM (OCT cube o SLO)
            check_true("DICOM generado existe", out.exists(), out.name)

            ds = pydicom.dcmread(str(out))
            check("PatientID en DICOM", ds.PatientID, noel)
            check("Modality es OPT", str(ds.Modality), "OPT")
            check("SOPClassUID OPT", str(ds.SOPClassUID), str(_SOP_OPT))
            check_true("NumberOfFrames > 0", int(ds.NumberOfFrames) > 0, str(ds.NumberOfFrames))
            check_true("PixelData presente", hasattr(ds, "PixelData"))
            print(f"       → {ds.NumberOfFrames} frames {ds.Columns}×{ds.Rows}px")
        except Exception as ex:
            print(f"  ✗ [{R}FAIL{E}] opt_to_dicom: {ex}")
            errors += 1

    # ── Test 4: MYOPI desde BMETR ────────────────────────────────────────────
    if bmetr_files:
        print(f"\n  [BMETR] {bmetr_files[0].split('/')[-1]}")
        result = read_opt(bmetr_files[0])
        myopi = result["myopi"]
        check_true("MYOPI JSON extraído", myopi is not None)
        if myopi:
            lp = myopi.get("leftOriginalParams", {}).get("biometry", {})
            rp = myopi.get("rightOriginalParams", {}).get("biometry", {})
            al_l = lp.get("al")
            al_r = rp.get("al")
            check_true("AL OS presente (float)", isinstance(al_l, float), f"{al_l:.3f} mm" if al_l else "None")
            check_true("AL OD presente (float)", isinstance(al_r, float), f"{al_r:.3f} mm" if al_r else "None")

    print(f"\n{'══ TODOS LOS TESTS PASARON ══' if errors == 0 else f'══ {errors} FALLARON ══'}\n")
    sys.exit(0 if errors == 0 else 1)
