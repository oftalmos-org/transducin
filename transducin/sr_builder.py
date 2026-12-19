# transducin/sr_builder.py
# SPDX-License-Identifier: Apache-2.0
#
# Generador de DICOM Structured Report TID 1500 (Measurement Report)
# usando highdicom. Recibe OCTClinicalData y un Dataset DICOM de referencia
# (la imagen OCT ya almacenada en Orthanc) y produce un .dcm SR válido.
#
# Estándar implementado:
#   TID 1500 (Measurement Report) con TID 1501 grupos separados por tipo
#   de estudio, con anatomic context conforme a Supplement 247 / DICOM 2025c:
#     - FindingSite con lateralidad (CID 4209 + CID 244)
#     - Modificadores topográficos S/I/N/T (SNOMED-CT)
#     - AlgorithmIdentification por grupo
#     - Grupos separados: macular | peripapillar RNFL | biometría
#
# Supp 247 Eyecare Templates (TID 6000-series) no están implementados en
# highdicom 0.22.0 (Python 3.9). Esta implementación anticipa su estructura
# usando los mecanismos disponibles en TID 1500/1501.
#
# Códigos de medición — corregidos tras la auditoría de terminología (ver ADR de
# terminología del SR). Los que se emitían antes (422453003, 422399008, 422995006,
# 422455005, 363932005, 363930007, 252017007, 397545004, 252014009, 252016006,
# 255454004, 255352004) no existen en SNOMED-CT, y 252416005 es «Histopathology test».
# Los lectores (api.py, verify_sr.py, Gass) siguen aceptando los SR ya guardados.
#
# Rejilla ETDRS — LOINC (CID 4285):
#   Grosor macular central (subcampo central)   LN 57109-1
#   Anillo interno superior/nasal/inferior/temporal  LN 57110-9/57111-7/57112-5/57113-3
#   Anillo externo superior/nasal/inferior/temporal  LN 57114-1/57115-8/57116-6/57117-4
#
# RNFL peripapilar (disco: anillo de 3.4 mm o cubo ONH) — DCM (CID 4283):
#   Promedio/inferior/superior/temporal/nasal   DCM 131264/131265/131266/131267/131268
#   Sitio: Optic nerve head. Solo el disco usa estos códigos.
#
# mRNFL (capa de fibras medida en un cubo macular) — privado 99OFTALMOS, para que nunca
# se confunda con la del disco:
#   MRNFLAVG / MRNFLSUP / MRNFLINF / MRNFLNAS / MRNFLTEMP   — sitio: Retina
#
# SNOMED-CT (comprobados contra la edición internacional):
#   C/D ratio    247225001 — Optic cup/disc ratio
#   VCDR         370937003 — Vertical cup disc ratio
#   AL           251692002 — Ocular axial length
#   CCT          422162007 — Central corneal thickness
#   K1           699664006 — Keratometry flat power (incluye el radio en mm)
#   K2           699662005 — Keratometry steep power (incluye el radio en mm)
#   Procedimiento 700070005 — Optical coherence tomography of retina
#
# Calidad de imagen: DCM 111029 — Image Quality Rating
#
# mGCIPL no tiene código estándar (Supplement 247 no lo cubre): privado 99OFTALMOS
#   MGCIPLAVG / MGCIPLSUP / MGCIPLINF / MGCIPLNAS / MGCIPLTEMP
#   MGCIPLMIN — mínimo foveal, lo único que reporta el PDF de Cirrus
#
# Códigos provisionales (99OFTALMOS — pending Supplement 247 / highdicom #406):
#   Disc area    DISCAREA  (99OFTALMOS) — Optic disc area (mm²)
#   Rim area     RIMAREA   (99OFTALMOS) — Neuroretinal rim area (mm²)
#   Cup volume   CUPVOL    (99OFTALMOS) — Optic cup volume (mm³)
#   ADR-034: HCDR, CUPAREA, CUPDEPMEAN, CUPDEPMAX, DISCDIAMH, DISCDIAMV, CUPDIAMH, CUPDIAMV
#   En Revo, 247225001 (Optic cup/disc ratio) = razón de áreas copa/disco (ADR-034).
#
# Anatomic sites (CID 4209):
#   Fovea centralis  67046006 — FoveaCentralis
#   Retina           5665001  — Retina
#   Optic nerve head 81016008 — OpticNerveHead
#   Eye              81745001 — Eye
#
# Topographic sector modifiers (SNOMED-CT):
#   Superior  264217000  Inferior  261089000
#   Nasal y temporal no tienen calificador en SNOMED-CT (los que se usaban no existen):
#   esos sectores van sin modificador; la dirección la da el código de la medición.

from __future__ import annotations

import logging
import math
import os
from datetime import datetime
from pathlib import Path

import highdicom as hd
import highdicom.sr as hd_sr
import pydicom
from highdicom.coding_schemes import CodingSchemeIdentificationItem
from pydicom.dataset import Dataset
from pydicom.sr.codedict import codes as dcm_codes
from pydicom.uid import generate_uid

from transducin.clinical_data import ETDRSGrid, OCTClinicalData, RNFLSectors, study_description_label
from transducin.dicom_config import (
    MANUFACTURER,
    MANUFACTURER_HEIDELBERG,
    MANUFACTURER_OPTOPOL,
    MANUFACTURER_TOPCON,
    MANUFACTURER_ZEISS,
    MODEL_CIRRUS,
    MODEL_REVO,
    MODEL_SPECTRALIS,
    MODEL_TOPCON,
    PRIVATE_SCHEME,
    PRIVATE_SCHEME_NAME,
    PRIVATE_SCHEME_ORG,
    RETINAOS_TRANSFER_SYNTAX,
    SOP_OPT,
)
from transducin.noel_id import dob_from_noel, is_valid_noel
from transducin.source_ref import source_ref

logger = logging.getLogger(__name__)

# ── Versión del algoritmo ─────────────────────────────────────────────────────
from transducin import __version__ as _TRANSDUCIN_VERSION

# ── Rejilla ETDRS (LOINC — CID 4285) ──────────────────────────────────────────
_CMT_CODE = hd_sr.CodedConcept("57109-1", "LN", "Macular Grid.Center Subfield Thickness")
_ETDRS_INNER_SUP = hd_sr.CodedConcept("57110-9", "LN", "Macular Grid.Inner Superior Subfield Thickness")
_ETDRS_INNER_NAS = hd_sr.CodedConcept("57111-7", "LN", "Macular Grid.Inner Nasal Subfield Thickness")
_ETDRS_INNER_INF = hd_sr.CodedConcept("57112-5", "LN", "Macular Grid.Inner Inferior Subfield Thickness")
_ETDRS_INNER_TEMP = hd_sr.CodedConcept("57113-3", "LN", "Macular Grid.Inner Temporal Subfield Thickness")
_ETDRS_OUTER_SUP = hd_sr.CodedConcept("57114-1", "LN", "Macular Grid.Outer Superior Subfield Thickness")
_ETDRS_OUTER_NAS = hd_sr.CodedConcept("57115-8", "LN", "Macular Grid.Outer Nasal Subfield Thickness")
_ETDRS_OUTER_INF = hd_sr.CodedConcept("57116-6", "LN", "Macular Grid.Outer Inferior Subfield Thickness")
_ETDRS_OUTER_TEMP = hd_sr.CodedConcept("57117-4", "LN", "Macular Grid.Outer Temporal Subfield Thickness")

# ── RNFL (DCM — CID 4283) ─────────────────────────────────────────────────────
_RNFL_AVG_CODE = hd_sr.CodedConcept("131264", "DCM", "RNFL average thickness")
_RNFL_INFERIOR_CODE = hd_sr.CodedConcept("131265", "DCM", "RNFL inferior sector thickness")
_RNFL_SUPERIOR_CODE = hd_sr.CodedConcept("131266", "DCM", "RNFL superior sector thickness")
_RNFL_TEMPORAL_CODE = hd_sr.CodedConcept("131267", "DCM", "RNFL temporal sector thickness")
_RNFL_NASAL_CODE = hd_sr.CodedConcept("131268", "DCM", "RNFL nasal sector thickness")

# ── RNFL peripapilar detallado (privado 99OFTALMOS; sin código DCM equivalente) ──
# Hemisferios, 12 horas de reloj (vistas como en la foto de fondo: 12 = superior; en OD las 3
# son nasal y en OS las 3 son temporal), desviación estándar y perfil TSNIT por ángulo
# anatómico (0 = temporal, 90 = superior, 180 = nasal, 270 = inferior).
_RNFL_HEMI_SUP_CODE = hd_sr.CodedConcept("RNFLHEMSUP", PRIVATE_SCHEME, "RNFL superior hemisphere thickness")
_RNFL_HEMI_INF_CODE = hd_sr.CodedConcept("RNFLHEMINF", PRIVATE_SCHEME, "RNFL inferior hemisphere thickness")
_RNFL_SD_CODE = hd_sr.CodedConcept("RNFLSD", PRIVATE_SCHEME, "RNFL ring profile standard deviation")
_RNFL_CLOCK_CODES = [
    hd_sr.CodedConcept(f"RNFLCLK{h:02d}", PRIVATE_SCHEME, f"RNFL clock hour {h} thickness") for h in range(1, 13)
]


def _rnfl_tsnit_code(angle_deg: int) -> hd_sr.CodedConcept:
    return hd_sr.CodedConcept(f"RNFLTSNIT{angle_deg:03d}", PRIVATE_SCHEME, f"RNFL ring thickness at {angle_deg} deg")


# ── mRNFL macular (privado 99OFTALMOS) ───────────────────────────────────────
# Los DCM 131264-131268 son RNFL peripapilar; la capa de fibras de un cubo macular es otra
# magnitud y lleva código propio.
_MRNFL_AVG_CODE = hd_sr.CodedConcept("MRNFLAVG", PRIVATE_SCHEME, "Macular RNFL average thickness")
_MRNFL_SUPERIOR_CODE = hd_sr.CodedConcept("MRNFLSUP", PRIVATE_SCHEME, "Macular RNFL superior sector thickness")
_MRNFL_INFERIOR_CODE = hd_sr.CodedConcept("MRNFLINF", PRIVATE_SCHEME, "Macular RNFL inferior sector thickness")
_MRNFL_NASAL_CODE = hd_sr.CodedConcept("MRNFLNAS", PRIVATE_SCHEME, "Macular RNFL nasal sector thickness")
_MRNFL_TEMPORAL_CODE = hd_sr.CodedConcept("MRNFLTEMP", PRIVATE_SCHEME, "Macular RNFL temporal sector thickness")

# ── Disco óptico (SNOMED-CT) ──────────────────────────────────────────────────
_CD_CODE = hd_sr.CodedConcept("247225001", "SCT", "Optic cup/disc ratio")
_VCDR_CODE = hd_sr.CodedConcept("370937003", "SCT", "Vertical cup disc ratio")
# Provisional — coding scheme privado 99OFTALMOS (CS ≤16 chars, sin hyphens)
# Registrado via CodingSchemeIdentificationSequence. Actualizar con Supp247.
_DISC_AREA_CODE = hd_sr.CodedConcept("DISCAREA", PRIVATE_SCHEME, "Optic disc area")
_RIM_AREA_CODE = hd_sr.CodedConcept("RIMAREA", PRIVATE_SCHEME, "Neuroretinal rim area")
_CUP_VOL_CODE = hd_sr.CodedConcept("CUPVOL", PRIVATE_SCHEME, "Optic cup volume")
# Disco óptico con nombre explícito (ADR-034) — provisionales 99OFTALMOS
_HCDR_CODE = hd_sr.CodedConcept("HCDR", PRIVATE_SCHEME, "Horizontal cup to disc ratio")
_CUP_AREA_CODE = hd_sr.CodedConcept("CUPAREA", PRIVATE_SCHEME, "Optic cup area")
_CUP_DEPTH_MEAN_CODE = hd_sr.CodedConcept("CUPDEPMEAN", PRIVATE_SCHEME, "Optic cup mean depth")
_CUP_DEPTH_MAX_CODE = hd_sr.CodedConcept("CUPDEPMAX", PRIVATE_SCHEME, "Optic cup maximum depth")
_DISC_DIAM_H_CODE = hd_sr.CodedConcept("DISCDIAMH", PRIVATE_SCHEME, "Optic disc horizontal diameter")
_DISC_DIAM_V_CODE = hd_sr.CodedConcept("DISCDIAMV", PRIVATE_SCHEME, "Optic disc vertical diameter")
_CUP_DIAM_H_CODE = hd_sr.CodedConcept("CUPDIAMH", PRIVATE_SCHEME, "Optic cup horizontal diameter")
_RIM_VOL_CODE = hd_sr.CodedConcept("RIMVOL", PRIVATE_SCHEME, "Neuroretinal rim volume")
_RIM_DISC_MIN_CODE = hd_sr.CodedConcept("RIMDISCMIN", PRIVATE_SCHEME, "Minimum rim to disc ratio")
_DDLS_CODE = hd_sr.CodedConcept("DDLS", PRIVATE_SCHEME, "Disc damage likelihood scale stage")
_CUP_VH_CODE = hd_sr.CodedConcept("CUPVHRATIO", PRIVATE_SCHEME, "Optic cup vertical to horizontal diameter ratio")
_QI_CODE = hd_sr.CodedConcept("QI", PRIVATE_SCHEME, "Quality index 0-10 (estimated)")
_CUP_DIAM_V_CODE = hd_sr.CodedConcept("CUPDIAMV", PRIVATE_SCHEME, "Optic cup vertical diameter")
# mGCIPL — sin código SNOMED/LOINC/DCM (Supplement 247 no lo cubre): privado 99OFTALMOS.
# El significado usa «mGCIPL» abreviado: Code Meaning es LO, máximo 64 caracteres.
_GCLIPL_AVG_CODE = hd_sr.CodedConcept("MGCIPLAVG", PRIVATE_SCHEME, "mGCIPL average thickness")
_GCLIPL_SUPERIOR_CODE = hd_sr.CodedConcept("MGCIPLSUP", PRIVATE_SCHEME, "mGCIPL superior sector thickness")
_GCLIPL_INFERIOR_CODE = hd_sr.CodedConcept("MGCIPLINF", PRIVATE_SCHEME, "mGCIPL inferior sector thickness")
_GCLIPL_NASAL_CODE = hd_sr.CodedConcept("MGCIPLNAS", PRIVATE_SCHEME, "mGCIPL nasal sector thickness")
_GCLIPL_TEMPORAL_CODE = hd_sr.CodedConcept("MGCIPLTEMP", PRIVATE_SCHEME, "mGCIPL temporal sector thickness")
# El PDF de Cirrus («Ganglion Cell OU Analysis») solo reporta el mGCIPL mínimo foveal, no un
# promedio de sector (cirrus_pdf_extractor._extract_ganglion lo guarda en global_avg). Son dos
# magnitudes distintas: con vendor zeiss_cirrus ese valor sale como MGCIPLMIN, no MGCIPLAVG.
_GCLIPL_MIN_CODE = hd_sr.CodedConcept("MGCIPLMIN", PRIVATE_SCHEME, "mGCIPL minimum thickness (fovea)")

# ── Revo: otras capas en la rejilla ETDRS y mínimo/máximo por sector (privado 99OFTALMOS) ───────────────
# Código = prefijo + sector (C, S1, N1, I1, T1, S2, N2, I2, T2); mínimo y máximo = prefijo + MIN/MAX + sector.
# RET = retina completa (los promedios usan LOINC 57109-1…57117-4), IRET = interna, ORET = externa, EZRPE = MZ/EZ-EPR.
_LAYER_GRIDS = {
    "inner_retina_grid": ("IRET", "Inner retina"),
    "outer_retina_grid": ("ORET", "Outer retina"),
    "ezrpe_grid": ("EZRPE", "MZ/EZ-RPE"),
}
_ETDRS_NAMES = {
    "C": "central",
    "S1": "inner superior",
    "N1": "inner nasal",
    "I1": "inner inferior",
    "T1": "inner temporal",
    "S2": "outer superior",
    "N2": "outer nasal",
    "I2": "outer inferior",
    "T2": "outer temporal",
}


def _layer_grid_measurements(grid, prefix: str, meaning: str, lat: str, with_mean: bool) -> list:
    out = []
    for key, name in _ETDRS_NAMES.items():
        site = [_finding_site(_SITE_FOVEA if key == "C" else _SITE_RETINA, lat)]
        value = getattr(grid, key, None)
        if with_mean and value is not None:
            code = hd_sr.CodedConcept(f"{prefix}{key}", PRIVATE_SCHEME, f"{meaning} {name} subfield thickness")
            out.append(_measurement(code, round(value, 1), _UM, f"{prefix}-{key}", site))
        for kind, values in (("MIN", grid.minimum), ("MAX", grid.maximum)):
            if values and values.get(key) is not None:
                code = hd_sr.CodedConcept(
                    f"{prefix}{kind}{key}", PRIVATE_SCHEME, f"{meaning} {name} subfield {kind.lower()}imum"
                )
                out.append(_measurement(code, round(values[key], 1), _UM, f"{prefix}-{kind}-{key}", site))
    return out


# ── Vista «Ganglionar» del Revo (privado 99OFTALMOS): anillo elíptico 0.5×0.6–2.0×2.4 mm ─────────
# Promedio (…AVG), mínimo (…MIN, percentil 1 del anillo) y 6 sectores de 60°: S, SN, IN, I, IT, ST.
# Capas: mRNFL = NFL (ILM a NFL/GCL), mGCIPL = GCL+IPL (NFL/GCL a IPL/INL), GCC = NFL+GCL+IPL.
_GANGLION_PREFIX = {
    "mrnfl_grid": ("MRNFL", "Macular RNFL"),
    "gcipl_grid": ("MGCIPL", "mGCIPL"),
    "gcc_grid": ("MGCC", "Macular GCC"),
}
_GANGLION_SECTOR_NAMES = {
    "S": "superior",
    "SN": "superonasal",
    "IN": "inferonasal",
    "I": "inferior",
    "IT": "inferotemporal",
    "ST": "superotemporal",
}


def _ganglion_codes(attr: str) -> list[tuple[str, hd_sr.CodedConcept]]:
    prefix, meaning = _GANGLION_PREFIX[attr]
    codes = [
        ("average", hd_sr.CodedConcept(f"{prefix}AVG", PRIVATE_SCHEME, f"{meaning} average thickness")),
        ("minimum", hd_sr.CodedConcept(f"{prefix}MIN", PRIVATE_SCHEME, f"{meaning} minimum thickness")),
    ]
    for key, name in _GANGLION_SECTOR_NAMES.items():
        codes.append((key, hd_sr.CodedConcept(f"{prefix}G{key}", PRIVATE_SCHEME, f"{meaning} {name} sector thickness")))
    codes.append(
        ("hemi_superior", hd_sr.CodedConcept(f"{prefix}HEMS", PRIVATE_SCHEME, f"{meaning} superior hemisphere"))
    )
    codes.append(
        ("hemi_inferior", hd_sr.CodedConcept(f"{prefix}HEMI", PRIVATE_SCHEME, f"{meaning} inferior hemisphere"))
    )
    return codes


# ── Biometría (SNOMED-CT) ─────────────────────────────────────────────────────
_AL_CODE = hd_sr.CodedConcept("251692002", "SCT", "Ocular axial length")
_CCT_CODE = hd_sr.CodedConcept("422162007", "SCT", "Central corneal thickness")
_ACD_CODE = hd_sr.CodedConcept("363948008", "SCT", "Depth of anterior chamber")
_LT_CODE = hd_sr.CodedConcept("370959001", "SCT", "Lens thickness")
_WTW_CODE = hd_sr.CodedConcept("251713001", "SCT", "Horizontal corneal diameter")
# Sin concepto SNOMED-CT/DCM seguro: códigos privados 99OFTALMOS
_PUPIL_CODE = hd_sr.CodedConcept("PUPILD", PRIVATE_SCHEME, "Pupil diameter")
_AL_SD_CODE = hd_sr.CodedConcept("ALSD", PRIVATE_SCHEME, "Axial length standard deviation")
_ACD_SD_CODE = hd_sr.CodedConcept("ACDSD", PRIVATE_SCHEME, "Anterior chamber depth standard deviation")
_LT_SD_CODE = hd_sr.CodedConcept("LTSD", PRIVATE_SCHEME, "Lens thickness standard deviation")
_CCT_SD_CODE = hd_sr.CodedConcept("CCTSD", PRIVATE_SCHEME, "Central corneal thickness standard deviation")
_BIO_N_CODE = hd_sr.CodedConcept("BIONSCANS", PRIVATE_SCHEME, "Number of valid biometry scans")
# Topografía corneal (Revo)
_TOPO_KM_CODE = hd_sr.CodedConcept("TOPOKM", PRIVATE_SCHEME, "Anterior corneal mean keratometry (SimK 3 mm)")
_TOPO_KPOST_CODE = hd_sr.CodedConcept("TOPOKPOST", PRIVATE_SCHEME, "Posterior corneal mean keratometry")
_K1_CODE = hd_sr.CodedConcept("699664006", "SCT", "Keratometry flat power")
_K2_CODE = hd_sr.CodedConcept("699662005", "SCT", "Keratometry steep power")
# K de la biometría tomada de la topografía del mismo ojo (Revo: el MYOPI trae las K vacías)
_KFLAT_AXIS_CODE = hd_sr.CodedConcept("KFLATAXIS", PRIVATE_SCHEME, "Keratometry flat meridian axis (TABO)")
_KTOPO_DAYS_CODE = hd_sr.CodedConcept("KTOPODAYS", PRIVATE_SCHEME, "Days between biometry and source topography")
# Kf/Ks de la topografía no llegan todavía a ±0.25 D frente al Revo: sólo salen con este interruptor.
_BIO_TOPO_KFKS = os.environ.get("TRANSDUCIN_BIO_TOPO_KFKS", "0") == "1"

_SQI_CODE = hd_sr.CodedConcept("111029", "DCM", "Image Quality Rating")
# TODO: DCM 111029 se define con rango 0-100 y unidad «%» (PS3.16 TID 2120). El SQI de
# Transducin sigue saliendo en su escala propia 0-1 con UCUM «1»: código correcto, rango no
# conforme. Reescalar exige volver a correr el corpus de validación; no se hace aquí.
# Evaluación cualitativa de calidad (DCM 111069)
_SQI_QUALITY_NAME = hd_sr.CodedConcept("SQIEVAL", PRIVATE_SCHEME, "SQI Quality Evaluation")
_SQI_QUALITY_CODE = hd_sr.CodedConcept("111069", "DCM", "Image quality is suboptimal")

# Umbral SQI para advertencia — leído en tiempo de importación para performance;
# override posible vía TRANSDUCIN_SQI_MIN_WARN=<0-10> (escala 0-10, default 5)
# Mismo umbral que la compuerta de disco (opt_extractor._DISC_SQI_MEAN_MIN): ~ «QI: NG» del Revo
_SQI_WARN_THRESHOLD = float(os.environ.get("TRANSDUCIN_SQI_MIN_WARN", "5")) / 10.0

# Procedimiento reportado
_OCT_PROC = hd_sr.CodedConcept("700070005", "SCT", "Optical coherence tomography of retina")

# Unidades UCUM
_UM = hd_sr.CodedConcept("um", "UCUM", "micrometer")
_MM = hd_sr.CodedConcept("mm", "UCUM", "millimeter")
_DIOPTER = hd_sr.CodedConcept("[diop]", "UCUM", "diopter")
_MM2 = hd_sr.CodedConcept("mm2", "UCUM", "square millimeter")
_MM3 = hd_sr.CodedConcept("mm3", "UCUM", "cubic millimeter")
_RATIO = hd_sr.CodedConcept("1", "UCUM", "no units")
_DEGREE = hd_sr.CodedConcept("deg", "UCUM", "degree")
_DAY = hd_sr.CodedConcept("d", "UCUM", "day")

# ── Sitios anatómicos (SNOMED-CT via CID 4209) ────────────────────────────────
_SITE_FOVEA = hd_sr.CodedConcept("67046006", "SCT", "Fovea centralis")
_SITE_RETINA = hd_sr.CodedConcept("5665001", "SCT", "Retina")
_SITE_OPTIC_HEAD = hd_sr.CodedConcept("81016008", "SCT", "Optic nerve head")
_SITE_EYE = hd_sr.CodedConcept("81745001", "SCT", "Eye")

# ── Lateralidad (SNOMED-CT via CID 244) ──────────────────────────────────────
_LAT_RIGHT = hd_sr.CodedConcept("24028007", "SCT", "Right")
_LAT_LEFT = hd_sr.CodedConcept("7771000", "SCT", "Left")

# ── Modificadores topográficos de sector (SNOMED-CT) ─────────────────────────
_MOD_SUPERIOR = hd_sr.CodedConcept("264217000", "SCT", "Superior")
_MOD_INFERIOR = hd_sr.CodedConcept("261089000", "SCT", "Inferior")
# Nasal y temporal van sin modificador: SNOMED-CT no tiene ese calificador y los códigos que
# se usaban no existen. La dirección queda en el código de la medición (uno por sector).

# ── Tablas de sectores ────────────────────────────────────────────────────────
# (atributo OCTClinicalData, label, código de medición, modificador topográfico)
_ETDRS_SECTORS = [
    ("C", "Center 1mm fovea", _CMT_CODE, None),
    ("S1", "Superior inner 3mm", _ETDRS_INNER_SUP, _MOD_SUPERIOR),
    ("N1", "Nasal inner 3mm", _ETDRS_INNER_NAS, None),
    ("I1", "Inferior inner 3mm", _ETDRS_INNER_INF, _MOD_INFERIOR),
    ("T1", "Temporal inner 3mm", _ETDRS_INNER_TEMP, None),
    ("S2", "Superior outer 6mm", _ETDRS_OUTER_SUP, _MOD_SUPERIOR),
    ("N2", "Nasal outer 6mm", _ETDRS_OUTER_NAS, None),
    ("I2", "Inferior outer 6mm", _ETDRS_OUTER_INF, _MOD_INFERIOR),
    ("T2", "Temporal outer 6mm", _ETDRS_OUTER_TEMP, None),
]

_RNFL_SECTORS = [
    ("global_avg", "RNFL global average", _RNFL_AVG_CODE, None),
    ("superior", "RNFL superior sector", _RNFL_SUPERIOR_CODE, _MOD_SUPERIOR),
    ("inferior", "RNFL inferior sector", _RNFL_INFERIOR_CODE, _MOD_INFERIOR),
    ("nasal", "RNFL nasal sector", _RNFL_NASAL_CODE, None),
    ("temporal", "RNFL temporal sector", _RNFL_TEMPORAL_CODE, None),
]

_MRNFL_SECTORS = [
    ("global_avg", "mRNFL global average", _MRNFL_AVG_CODE, None),
    ("superior", "mRNFL superior sector", _MRNFL_SUPERIOR_CODE, _MOD_SUPERIOR),
    ("inferior", "mRNFL inferior sector", _MRNFL_INFERIOR_CODE, _MOD_INFERIOR),
    ("nasal", "mRNFL nasal sector", _MRNFL_NASAL_CODE, None),
    ("temporal", "mRNFL temporal sector", _MRNFL_TEMPORAL_CODE, None),
]

_GCLIPL_SECTORS = [
    ("global_avg", "mGCIPL global average", _GCLIPL_AVG_CODE, None),
    ("superior", "mGCIPL superior sector", _GCLIPL_SUPERIOR_CODE, _MOD_SUPERIOR),
    ("inferior", "mGCIPL inferior sector", _GCLIPL_INFERIOR_CODE, _MOD_INFERIOR),
    ("nasal", "mGCIPL nasal sector", _GCLIPL_NASAL_CODE, None),
    ("temporal", "mGCIPL temporal sector", _GCLIPL_TEMPORAL_CODE, None),
]


def _to_dicom_pn(name: str) -> str:
    """Convierte nombre de filename Revo al formato DICOM PN (Apellidos^Nombres).

    Formato Revo: 'JAURRIETA HINOJOS_JESUS NOEL'
    Formato DICOM PN: 'JAURRIETA HINOJOS^JESUS NOEL'
    Si el nombre ya contiene '^' o no contiene '_', se retorna sin cambios.
    """
    if not name:
        return name
    if "^" in name:
        return name
    if "_" in name:
        parts = name.split("_", 1)
        return f"{parts[0].strip()}^{parts[1].strip()}"
    return name


def _make_tracking(label: str) -> hd_sr.TrackingIdentifier:
    return hd_sr.TrackingIdentifier(uid=generate_uid(), identifier=label)


def _lat_code(laterality: str) -> hd_sr.CodedConcept:
    return _LAT_RIGHT if laterality.upper() in ("R", "OD") else _LAT_LEFT


def _finding_site(
    site: hd_sr.CodedConcept,
    laterality: str,
    modifier: hd_sr.CodedConcept | None = None,
) -> hd_sr.FindingSite:
    return hd_sr.FindingSite(
        anatomic_location=site,
        laterality=_lat_code(laterality),
        topographical_modifier=modifier,
    )


def _algo_id(vendor: str = "optopol_revo", source_file: str = "") -> hd_sr.AlgorithmIdentification:
    if vendor == "zeiss_cirrus":
        if source_file.lower().endswith(".pdf"):
            params = ["Cirrus HD-OCT PDF export OCR (pdfplumber/PyMuPDF)"]
        else:
            params = ["Cirrus HD-OCT private tags (0073,xxxx) — EX.DCM"]
    elif vendor == "heidelberg_spectralis":
        params = ["Heidelberg Spectralis E2E layer contours (Transducin measurement)"]
    elif vendor == "topcon_dri_oct":
        params = ["Topcon DRI OCT FDA layer contours (Transducin measurement)"]
    elif vendor == "optopol_revo":
        params = ["Revo FC130 internal segmentation (NFL/BM/GCL/INL/TOP layers)"]
    else:
        params = [f"Transducin measurement ({vendor or 'unknown device'})"]
    return hd_sr.AlgorithmIdentification(
        name="Transducin",
        version=_TRANSDUCIN_VERSION,
        parameters=params,
    )


def _measurement(
    name_code: hd_sr.CodedConcept,
    value: float,
    unit: hd_sr.CodedConcept,
    label: str,
    finding_sites: list | None = None,
) -> hd_sr.Measurement:
    return hd_sr.Measurement(
        name=name_code,
        value=value,
        unit=unit,
        tracking_identifier=_make_tracking(label),
        finding_sites=finding_sites,
    )


def _build_macular_group(
    data: OCTClinicalData,
) -> hd_sr.MeasurementsAndQualitativeEvaluations | None:
    """Grupo TID 1501 para mediciones maculares: CMT, ETDRS 9-sector, mRNFL, mGCIPL."""
    lat = data.laterality or "R"
    measurements: list[hd_sr.Measurement] = []

    # CMT
    if data.cmt_um is not None:
        measurements.append(
            _measurement(
                _CMT_CODE,
                data.cmt_um,
                _UM,
                "CMT",
                finding_sites=[_finding_site(_SITE_FOVEA, lat)],
            )
        )

    # ETDRS 9 sectores
    if data.etdrs_grid is not None:
        for attr, label, code, mod in _ETDRS_SECTORS:
            val = getattr(data.etdrs_grid, attr, None)
            if val is not None:
                site = _SITE_FOVEA if mod is None else _SITE_RETINA
                measurements.append(
                    _measurement(
                        code,
                        val,
                        _UM,
                        f"ETDRS-{attr}",
                        finding_sites=[_finding_site(site, lat, mod)],
                    )
                )

    # mRNFL macular (de scan macular, no peripapillar)
    if data.rnfl is not None and data.study_type in ("macular", "rnfl", "oct"):
        for attr, label, code, mod in _MRNFL_SECTORS:
            val = getattr(data.rnfl, attr, None)
            if val is not None:
                measurements.append(
                    _measurement(
                        code,
                        val,
                        _UM,
                        label,
                        finding_sites=[_finding_site(_SITE_RETINA, lat, mod)],
                    )
                )

    # mGCIPL
    if data.gcl_ipl is not None:
        for attr, label, code, mod in _GCLIPL_SECTORS:
            val = getattr(data.gcl_ipl, attr, None)
            if val is not None:
                if attr == "global_avg" and data.vendor == "zeiss_cirrus":
                    code, label = _GCLIPL_MIN_CODE, "foveal minimum"
                measurements.append(
                    _measurement(
                        code,
                        val,
                        _UM,
                        f"mGCIPL-{label}",
                        finding_sites=[_finding_site(_SITE_RETINA, lat, mod)],
                    )
                )

    # Revo: mínimo y máximo de la retina completa, y las otras capas
    if data.etdrs_grid is not None:
        measurements.extend(_layer_grid_measurements(data.etdrs_grid, "RET", "Retina", lat, with_mean=False))
    for attr, (prefix, meaning) in _LAYER_GRIDS.items():
        grid = getattr(data, attr, None)
        if grid is not None and grid.has_data():
            measurements.extend(_layer_grid_measurements(grid, prefix, meaning, lat, with_mean=True))

    # Revo, vista «Ganglionar»
    for attr in _GANGLION_PREFIX:
        grid = getattr(data, attr, None)
        if grid is None or not grid.has_data():
            continue
        for key, code in _ganglion_codes(attr):
            val = getattr(grid, key, None)
            if val is not None:
                measurements.append(
                    _measurement(
                        code,
                        round(val, 1),
                        _UM,
                        f"{_GANGLION_PREFIX[attr][0]}-{key}",
                        finding_sites=[_finding_site(_SITE_RETINA, lat)],
                    )
                )

    # SQI promedio del cubo (indicador de calidad de adquisición)
    qualitative_evals: list[hd_sr.QualitativeEvaluation] = []
    if data.sqi_mean is not None and data.sqi_mean > 0:  # 0.0 es «sin dato», no una calidad medida
        measurements.append(
            _measurement(
                _SQI_CODE,
                round(data.sqi_mean, 4),
                _RATIO,
                "SQI-mean",
                finding_sites=[_finding_site(_SITE_EYE, lat)],
            )
        )
        # Advertencia cualitativa cuando SQI < umbral configurable
        if data.sqi_mean < _SQI_WARN_THRESHOLD or data.low_quality:
            qualitative_evals.append(
                hd_sr.QualitativeEvaluation(
                    name=_SQI_QUALITY_NAME,
                    value=_SQI_QUALITY_CODE,
                )
            )

    if not measurements:
        return None

    return hd_sr.MeasurementsAndQualitativeEvaluations(
        tracking_identifier=_make_tracking(f"Transducin-macular-{lat}-{data.study_date}"),
        finding_sites=[_finding_site(_SITE_RETINA, lat)],
        algorithm_id=_algo_id(data.vendor, data.source_file),
        measurements=measurements,
        qualitative_evaluations=qualitative_evals if qualitative_evals else None,
    )


def _build_peripapillary_group(
    data: OCTClinicalData,
) -> hd_sr.MeasurementsAndQualitativeEvaluations | None:
    """Grupo TID 1501 para RNFL peripapillar (ring 3.4 mm) y C/D ratio."""
    lat = data.laterality or "R"
    measurements: list[hd_sr.Measurement] = []

    # RNFL peripapillar (scan optic_nerve = Cirrus ONH cube,
    #                     rnfl_circle    = Spectralis / Topcon circle scan 3.4 mm)
    if data.rnfl is not None and data.study_type in ("optic_nerve", "rnfl_circle", "wide_3d"):
        for attr, label, code, mod in _RNFL_SECTORS:
            val = getattr(data.rnfl, attr, None)
            if val is not None:
                measurements.append(
                    _measurement(
                        code,
                        val,
                        _UM,
                        f"pRNFL-{label}",
                        finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat, mod)],
                    )
                )

    # Detalle del anillo (solo cuando el equipo da el cubo y se calcula el perfil)
    if data.rnfl is not None and data.study_type in ("optic_nerve", "wide_3d"):
        site = [_finding_site(_SITE_OPTIC_HEAD, lat)]
        for value, code, label in (
            (data.rnfl.hemi_superior, _RNFL_HEMI_SUP_CODE, "pRNFL-hemi-superior"),
            (data.rnfl.hemi_inferior, _RNFL_HEMI_INF_CODE, "pRNFL-hemi-inferior"),
            (data.rnfl.profile_sd, _RNFL_SD_CODE, "pRNFL-profile-SD"),
        ):
            if value is not None:
                measurements.append(_measurement(code, round(value, 1), _UM, label, finding_sites=site))
        for hour, value in enumerate(data.rnfl.clock_hours or [], start=1):
            if value is not None:
                measurements.append(
                    _measurement(_RNFL_CLOCK_CODES[hour - 1], round(value, 1), _UM, f"pRNFL-clock-{hour}", site)
                )
        tsnit = data.rnfl.tsnit or []
        step = 360 // len(tsnit) if tsnit else 0
        for i, value in enumerate(tsnit):
            if value is not None:
                angle = i * step
                measurements.append(
                    _measurement(_rnfl_tsnit_code(angle), round(value, 1), _UM, f"pRNFL-TSNIT-{angle:03d}", site)
                )

    # C/D ratio — en Revo (cup_method definido) es la razón de áreas copa/disco (ADR-034)
    if data.cup_disc_ratio is not None:
        measurements.append(
            _measurement(
                _CD_CODE,
                data.cup_disc_ratio,
                _RATIO,
                "C/D area ratio" if data.cup_method else "C/D ratio",
                finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)],
            )
        )
    # Vertical C/D ratio (VCDR) — SNOMED-CT 370937003
    if data.vcdr is not None:
        measurements.append(
            _measurement(
                _VCDR_CODE,
                data.vcdr,
                _RATIO,
                "Vertical C/D ratio",
                finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)],
            )
        )
    # Disc area — código provisional 99OFTALMOS (pending Supp247 / highdicom #406)
    if data.disc_area_mm2 is not None:
        measurements.append(
            _measurement(
                _DISC_AREA_CODE,
                data.disc_area_mm2,
                _MM2,
                "Optic disc area",
                finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)],
            )
        )
    # Rim area — código provisional 99OFTALMOS
    if data.rim_area_mm2 is not None:
        measurements.append(
            _measurement(
                _RIM_AREA_CODE,
                data.rim_area_mm2,
                _MM2,
                "Neuroretinal rim area",
                finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)],
            )
        )
    # Cup volume — código provisional 99OFTALMOS
    if data.cup_vol_mm3 is not None:
        measurements.append(
            _measurement(
                _CUP_VOL_CODE,
                data.cup_vol_mm3,
                _MM3,
                "Optic cup volume",
                finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)],
            )
        )

    # Disco óptico con nombre explícito (ADR-034)
    for value, code, unit, label in (
        (data.hcdr, _HCDR_CODE, _RATIO, "Horizontal C/D ratio"),
        (data.cup_area_mm2, _CUP_AREA_CODE, _MM2, "Optic cup area"),
        (data.cup_depth_mean_mm, _CUP_DEPTH_MEAN_CODE, _MM, "Optic cup mean depth"),
        (data.cup_depth_max_mm, _CUP_DEPTH_MAX_CODE, _MM, "Optic cup maximum depth"),
        (data.disc_diam_h_mm, _DISC_DIAM_H_CODE, _MM, "Optic disc horizontal diameter"),
        (data.disc_diam_v_mm, _DISC_DIAM_V_CODE, _MM, "Optic disc vertical diameter"),
        (data.cup_diam_h_mm, _CUP_DIAM_H_CODE, _MM, "Optic cup horizontal diameter"),
        (data.cup_diam_v_mm, _CUP_DIAM_V_CODE, _MM, "Optic cup vertical diameter"),
        (data.rim_vol_mm3, _RIM_VOL_CODE, _MM3, "Neuroretinal rim volume"),
        (data.rim_disc_min, _RIM_DISC_MIN_CODE, _RATIO, "Minimum rim/disc ratio"),
        (data.ddls, _DDLS_CODE, _RATIO, "DDLS stage"),
        (data.cup_vh_ratio, _CUP_VH_CODE, _RATIO, "Cup V/H ratio"),
    ):
        if value is not None:
            measurements.append(
                _measurement(code, value, unit, label, finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)])
            )

    if not measurements:
        return None

    # SQI del cubo, también en el grupo de disco (antes solo iba en el macular)
    if data.sqi_mean is not None and data.sqi_mean > 0 and data.study_type in ("optic_nerve", "wide_3d"):
        measurements.append(
            _measurement(_SQI_CODE, round(data.sqi_mean, 4), _RATIO, "SQI-mean", [_finding_site(_SITE_EYE, lat)])
        )
        if data.qi is not None:
            measurements.append(_measurement(_QI_CODE, data.qi, _RATIO, "QI", [_finding_site(_SITE_EYE, lat)]))

    # Calidad subóptima (QI NG): el visor no debe usar estas medidas en la progresión
    poor = data.low_quality or (data.sqi_mean is not None and 0 < data.sqi_mean < _SQI_WARN_THRESHOLD)
    qualitative_evals = [hd_sr.QualitativeEvaluation(name=_SQI_QUALITY_NAME, value=_SQI_QUALITY_CODE)] if poor else None

    return hd_sr.MeasurementsAndQualitativeEvaluations(
        tracking_identifier=_make_tracking(f"Transducin-peripapillary-{lat}-{data.study_date}"),
        finding_sites=[_finding_site(_SITE_OPTIC_HEAD, lat)],
        algorithm_id=_algo_id(data.vendor, data.source_file),
        measurements=measurements,
        qualitative_evaluations=qualitative_evals,
    )


def _build_biometry_group(
    data: OCTClinicalData,
) -> hd_sr.MeasurementsAndQualitativeEvaluations | None:
    """Grupo TID 1501 para biometría: AL, CCT, K1/K2 (potencia en D), ACD, LT, WTW, pupila, SD y tomas válidas.

    Con ``low_quality`` (en Revo, QI estimado < 4) lleva la evaluación 111069. El «NG» del equipo no está en el .opt.
    """
    lat = data.laterality or "R"
    site = [_finding_site(_SITE_EYE, lat)]
    measurements: list[hd_sr.Measurement] = []

    def add(code: hd_sr.CodedConcept, value: float | None, unit: hd_sr.CodedConcept, label: str) -> None:
        if value is not None and math.isfinite(value):
            measurements.append(_measurement(code, round(float(value), 4), unit, label, finding_sites=site))

    add(_AL_CODE, data.axial_length_mm, _MM, "Axial length")
    add(_CCT_CODE, None if data.cct_um is None else data.cct_um / 1000.0, _MM, "CCT")
    # 699664006 / 699662005 son potencias: el radio (mm) se manda en dioptrías, D = 337.5 / R
    add(_K1_CODE, _radius_to_diopters(data.k1_mm), _DIOPTER, "K1 flat power")
    add(_K2_CODE, _radius_to_diopters(data.k2_mm), _DIOPTER, "K2 steep power")
    add(_ACD_CODE, data.acd_mm, _MM, "ACD")
    add(_LT_CODE, data.lens_thickness_mm, _MM, "Lens thickness")
    add(_WTW_CODE, data.wtw_mm, _MM, "WTW")
    add(_PUPIL_CODE, data.pupil_mm, _MM, "Pupil diameter")
    add(_AL_SD_CODE, data.axial_length_sd_mm, _MM, "Axial length SD")
    add(_ACD_SD_CODE, data.acd_sd_mm, _MM, "ACD SD")
    add(_LT_SD_CODE, data.lens_thickness_sd_mm, _MM, "Lens thickness SD")
    add(_CCT_SD_CODE, data.cct_sd_um, _UM, "CCT SD")
    if measurements:
        add(_BIO_N_CODE, None if data.biometry_n_valid is None else float(data.biometry_n_valid), _RATIO, "Valid scans")

    if not measurements:
        return None

    qualitative = None
    if data.low_quality:
        qualitative = [hd_sr.QualitativeEvaluation(name=_SQI_QUALITY_NAME, value=_SQI_QUALITY_CODE)]

    return hd_sr.MeasurementsAndQualitativeEvaluations(
        tracking_identifier=_make_tracking(f"Transducin-biometry-{lat}-{data.study_date}"),
        finding_sites=site,
        measurements=measurements,
        qualitative_evaluations=qualitative,
    )


def _build_biometry_k_group(
    data: OCTClinicalData,
) -> hd_sr.MeasurementsAndQualitativeEvaluations | None:
    """K de la biometría tomada de la topografía del mismo ojo y día, en su propio grupo.

    Km y eje siempre; Kf/Ks sólo con TRANSDUCIN_BIO_TOPO_KFKS=1 y si el MYOPI no trajo las suyas. El identificador
    termina en ``-Ktopo-<adquisición de la topografía>``. TopoTQF ≠ 1 o ausente: 111069 en este grupo (no en el de
    AL/ACD/LT, que no dependen de la topografía).
    """
    if not data.bio_topo_source or data.study_type != "biometry":
        return None
    lat = data.laterality or "R"
    site = [_finding_site(_SITE_EYE, lat)]
    measurements: list[hd_sr.Measurement] = []

    def add(code: hd_sr.CodedConcept, value: float | None, unit: hd_sr.CodedConcept, label: str) -> None:
        if value is not None and math.isfinite(value):
            measurements.append(_measurement(code, round(float(value), 4), unit, label, finding_sites=site))

    if _BIO_TOPO_KFKS and data.k1_mm is None and data.k2_mm is None:
        add(_K1_CODE, data.bio_topo_kf_d, _DIOPTER, "K1 flat power (topography)")
        add(_K2_CODE, data.bio_topo_ks_d, _DIOPTER, "K2 steep power (topography)")
    add(_TOPO_KM_CODE, data.bio_topo_km_d, _DIOPTER, "Km anterior (topography)")
    add(_KFLAT_AXIS_CODE, data.bio_topo_axis_deg, _DEGREE, "K flat axis (topography)")
    add(_KTOPO_DAYS_CODE, None if data.bio_topo_days is None else float(data.bio_topo_days), _DAY, "Topography gap")
    if not measurements:
        return None
    qualitative = None
    if data.bio_topo_tqf != 1:
        qualitative = [hd_sr.QualitativeEvaluation(name=_SQI_QUALITY_NAME, value=_SQI_QUALITY_CODE)]
    return hd_sr.MeasurementsAndQualitativeEvaluations(
        tracking_identifier=_make_tracking(
            f"Transducin-biometry-K-{lat}-{data.study_date}-Ktopo-{data.bio_topo_source}"
        ),
        finding_sites=site,
        measurements=measurements,
        qualitative_evaluations=qualitative,
    )


def _radius_to_diopters(radius_mm: float | None) -> float | None:
    if radius_mm is None or not radius_mm > 0:
        return None
    return 337.5 / radius_mm


def _build_topography_group(
    data: OCTClinicalData,
) -> hd_sr.MeasurementsAndQualitativeEvaluations | None:
    """Grupo TID 1501 de topografía corneal (Revo): Km anterior, K posterior y CCT; 111069 si TopoTQF ≠ 1."""
    lat = data.laterality or "R"
    site = [_finding_site(_SITE_EYE, lat)]
    measurements: list[hd_sr.Measurement] = []

    def add(code: hd_sr.CodedConcept, value: float | None, unit: hd_sr.CodedConcept, label: str) -> None:
        if value is not None and math.isfinite(value):
            measurements.append(_measurement(code, round(float(value), 4), unit, label, finding_sites=site))

    add(_TOPO_KM_CODE, data.topo_km_d, _DIOPTER, "Km anterior")
    add(_TOPO_KPOST_CODE, data.topo_kpost_d, _DIOPTER, "K posterior")
    add(_CCT_CODE, None if data.topo_cct_um is None else data.topo_cct_um / 1000.0, _MM, "CCT topography")
    if not measurements:
        return None

    qualitative = None
    if data.topo_tqf is not None and data.topo_tqf != 1:
        qualitative = [hd_sr.QualitativeEvaluation(name=_SQI_QUALITY_NAME, value=_SQI_QUALITY_CODE)]

    return hd_sr.MeasurementsAndQualitativeEvaluations(
        tracking_identifier=_make_tracking(f"Transducin-topography-{lat}-{data.study_date}"),
        finding_sites=site,
        measurements=measurements,
        qualitative_evaluations=qualitative,
    )


def build_sr(
    data: OCTClinicalData,
    reference_dataset: Dataset | None = None,
    output_path: Path | None = None,
    study_instance_uid: str | None = None,
) -> Dataset:
    """Construye un DICOM SR TID 1500 desde OCTClinicalData.

    Genera hasta tres grupos TID 1501 según el tipo de estudio:
      - Grupo macular:       CMT + ETDRS 9s + mRNFL + mGCIPL
                             FindingSite: Retina / FoveaCentralis + lateralidad
      - Grupo peripapillar:  RNFL ring 3.4 mm (S/I/N/T) + C/D ratio
                             FindingSite: OpticNerveHead + lateralidad
      - Grupo biometría:     AL + CCT + K1 + K2
                             FindingSite: Eye + lateralidad

    Cada grupo incluye AlgorithmIdentification("Transducin", version) y
    modificadores topográficos S/I/N/T por sector (SNOMED-CT).

    Args:
        data:               Mediciones clínicas extraídas del .opt.
        reference_dataset:  Dataset DICOM de imagen OCT de referencia (opcional).
        output_path:        Si se provee, guarda el SR en disco.
        study_instance_uid: StudyInstanceUID a usar (p.ej. obtenido vía
                            resolve_study_uid para colocar el SR en el mismo
                            estudio que las imágenes OCT del paciente). Si None,
                            se usa el UID del reference_dataset o uno nuevo.

    Returns:
        Dataset pydicom del SR (ComprehensiveSR TID 1500).
    """
    from transducin.shadow_log import record_emission  # solo lectura; nunca lanza; no-op si está desactivado

    record_emission(data, "sr", study_instance_uid)
    # ADR-026: el NOEL ID ya no es obligatorio. PatientID = data.patient_id
    # (alias NOEL → identificador original de la fuente → vacío; DICOM Tipo 2).
    patient_id = data.patient_id
    if data.noel_id and not is_valid_noel(data.noel_id):
        logger.warning("noel_id no cumple formato NOEL — SR generado de todas formas.")
    elif not patient_id:
        logger.info("SR sin PatientID: el estudio queda identificado solo por su StudyInstanceUID.")

    ref_ds = reference_dataset if reference_dataset is not None else _minimal_reference(data)

    # Inyectar StudyInstanceUID resuelto — esto hace que el SR quede en el mismo
    # estudio DICOM que las imágenes OCT ya presentes en Orthanc/PACS.
    if study_instance_uid:
        ref_ds.StudyInstanceUID = study_instance_uid

    # ── Vendor-specific manufacturer/model ─────────────────────────────────
    if data.vendor == "zeiss_cirrus":
        _manufacturer = MANUFACTURER_ZEISS
        _model = MODEL_CIRRUS
    elif data.vendor == "heidelberg_spectralis":
        _manufacturer = MANUFACTURER_HEIDELBERG
        _model = MODEL_SPECTRALIS
    elif data.vendor.startswith("topcon"):
        _manufacturer = MANUFACTURER_TOPCON
        _model = MODEL_TOPCON
    else:
        _manufacturer = MANUFACTURER_OPTOPOL
        _model = MODEL_REVO

    # ── Observation context ────────────────────────────────────────────────
    # Device Observer only (TID 1500 §C.17.3 — software analysis is Device,
    # not Person). Person observer would be a reviewing physician; we omit
    # until/unless a human signs the report.
    _device_uid = data.device_serial if data.device_serial else str(generate_uid())

    obs_ctx = hd_sr.ObservationContext(
        observer_device_context=hd_sr.ObserverContext(
            observer_type=dcm_codes.cid270.Device,
            observer_identifying_attributes=hd_sr.DeviceObserverIdentifyingAttributes(
                uid=_device_uid,
                name=f"{_manufacturer} {_model}",
            ),
        ),
    )

    # ── Construir grupos según tipo de estudio ─────────────────────────────
    groups: list[hd_sr.MeasurementsAndQualitativeEvaluations] = []

    macular_group = _build_macular_group(data)
    if macular_group is not None:
        groups.append(macular_group)

    peripap_group = _build_peripapillary_group(data)
    if peripap_group is not None:
        groups.append(peripap_group)

    biometry_group = _build_biometry_group(data)
    if biometry_group is not None:
        groups.append(biometry_group)

    biometry_k_group = _build_biometry_k_group(data)
    if biometry_k_group is not None:
        groups.append(biometry_k_group)

    topography_group = _build_topography_group(data)
    if topography_group is not None:
        groups.append(topography_group)

    if not groups:
        # SR vacío válido (p.ej. fundus/angio sin métricas)
        logger.warning("OCTClinicalData sin mediciones — SR generado sin grupos de medición.")
        groups.append(
            hd_sr.MeasurementsAndQualitativeEvaluations(
                tracking_identifier=_make_tracking(f"Transducin-empty-{data.study_type}-{data.laterality}"),
            )
        )

    # ── MeasurementReport TID 1500 ─────────────────────────────────────────
    report = hd_sr.MeasurementReport(
        observation_context=obs_ctx,
        procedure_reported=_OCT_PROC,
        imaging_measurements=groups,
    )

    # ── ComprehensiveSR ────────────────────────────────────────────────────
    # Registrar coding scheme privado (DICOM PS3.3 C.12.1)
    _private_cs = CodingSchemeIdentificationItem(
        designator=PRIVATE_SCHEME,
        name=PRIVATE_SCHEME_NAME,
        responsible_organization=PRIVATE_SCHEME_ORG,
    )

    now = datetime.now()
    sr = hd.sr.ComprehensiveSR(
        evidence=[ref_ds],
        content=report,
        series_instance_uid=generate_uid(),
        series_number=900,
        sop_instance_uid=generate_uid(),
        instance_number=1,
        manufacturer=_manufacturer,
        is_final=True,
        coding_schemes=[_private_cs],
    )

    sr.ManufacturerModelName = _model
    sr.DeviceSerialNumber = data.device_serial or ""
    sr.PatientID = patient_id
    # El nombre cae al alias NOEL (como antes), nunca al identificador de la fuente.
    sr.PatientName = _to_dicom_pn(data.patient_name) or data.noel_id
    # Fecha de nacimiento: solo de datos de origen o de un NOEL válido (ADR-026).
    sr.PatientBirthDate = data.patient_dob or dob_from_noel(data.noel_id)
    sr.StudyDate = data.study_date or now.strftime("%Y%m%d")
    sr.StudyDescription = study_description_label(data.study_type, data.laterality)
    sr.ContentDate = now.strftime("%Y%m%d")
    sr.ContentTime = now.strftime("%H%M%S.%f")

    if data.acquisition_time:  # con qué toma va este SR cuando hay varias del mismo ojo
        sr.SeriesDate = sr.StudyDate
        sr.SeriesTime = data.acquisition_time

    # Trazabilidad Transducin (private tags 0009,xx)
    sr.add_new((0x0009, 0x0010), "LO", MANUFACTURER)
    sr.add_new((0x0009, 0x1001), "CS", data.extraction_confidence.upper())
    sr.add_new((0x0009, 0x1002), "LO", source_ref(data.source_file))
    sr.add_new((0x0009, 0x1003), "LO", f"Transducin/{_TRANSDUCIN_VERSION}")

    if output_path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        sr.save_as(str(output_path), write_like_original=False)
        logger.info(
            "SR guardado: %s (patient_id_source=%s, groups=%d)", output_path, data.patient_id_source, len(groups)
        )

    return sr


def _minimal_reference(data: OCTClinicalData) -> Dataset:
    """Crea un Dataset mínimo de referencia cuando no hay imagen OCT disponible."""
    from pydicom.dataset import FileMetaDataset

    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = SOP_OPT
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = RETINAOS_TRANSFER_SYNTAX

    ds = Dataset()
    ds.file_meta = file_meta
    ds.ensure_file_meta()

    ds.SOPClassUID = SOP_OPT
    ds.SOPInstanceUID = generate_uid()
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientID = data.patient_id
    ds.PatientName = _to_dicom_pn(data.patient_name) or data.noel_id
    ds.PatientBirthDate = data.patient_dob or dob_from_noel(data.noel_id)
    ds.PatientSex = ""
    ds.StudyDate = data.study_date or datetime.now().strftime("%Y%m%d")
    ds.StudyTime = data.study_time or ""
    ds.AccessionNumber = ""
    ds.StudyID = ""
    ds.StudyDescription = study_description_label(data.study_type, data.laterality)
    ds.ReferringPhysicianName = ""
    ds.Modality = "OPT"
    ds.SeriesNumber = 1
    ds.InstanceNumber = 1
    ds.ImageLaterality = data.laterality or ""
    ds.Rows = 1
    ds.Columns = 1
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelData = b"\x00"

    return ds


# ─────────────────────────────────────────────────────────────────────────────
# TESTS  —  python transducin/sr_builder.py
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    import tempfile

    logging.basicConfig(level=logging.INFO)
    G, R, E = "\033[92m", "\033[91m", "\033[0m"
    errors = 0

    def check(label, condition, detail=""):
        global errors
        ok = bool(condition)
        print(
            f"  {'✓' if ok else '✗'} [{G + 'PASS' + E if ok else R + 'FAIL' + E}] {label}"
            + (f": {detail}" if detail else "")
        )
        if not ok:
            errors += 1

    print("\n══ sr_builder — TID 1500 + anatomic context (Fase 2) ══")

    # Datos de prueba con Siltspook — scan macular OS
    cd_mac = OCTClinicalData(
        noel_id="GHSI20000101",
        vendor="optopol_revo",
        source_file="GHOST_SILTSPOOK_20000101_120000_OS_OCT.opt",
        study_date="20000101",
        study_time="120000",
        laterality="L",
        study_type="macular",
        patient_name="SILTSPOOK^GHOST",
        patient_dob="20000101",
        cmt_um=245.5,
        etdrs_grid=ETDRSGrid(C=245.5, S1=310.0, N1=295.0, I1=305.0, T1=288.0),
        rnfl=RNFLSectors(global_avg=95.3, superior=112.0, inferior=118.0),
        gcl_ipl=RNFLSectors(global_avg=78.0, superior=82.0, inferior=76.0),
        extraction_confidence="assumed",
    )

    # Scan optic nerve OD — solo RNFL peripapillar
    cd_onh = OCTClinicalData(
        noel_id="GHSI20000101",
        vendor="optopol_revo",
        source_file="GHOST_SILTSPOOK_20000101_120100_OD_OCT.opt",
        study_date="20000101",
        laterality="R",
        study_type="optic_nerve",
        patient_name="SILTSPOOK^GHOST",
        rnfl=RNFLSectors(global_avg=107.0, superior=135.0, inferior=128.0, nasal=75.0, temporal=88.0),
        cup_disc_ratio=0.35,
        vcdr=0.28,
        disc_area_mm2=1.872,
        rim_area_mm2=1.412,
        cup_vol_mm3=0.063,
        extraction_confidence="confirmed",
    )

    # Circle scan pRNFL — Spectralis / Topcon
    cd_circle = OCTClinicalData(
        noel_id="GHSI20000101",
        vendor="heidelberg_spectralis",
        source_file="GHOST_SILTSPOOK_20000101_090000_OD_E2E.e2e",
        study_date="20000101",
        laterality="R",
        study_type="rnfl_circle",
        patient_name="SILTSPOOK^GHOST",
        rnfl=RNFLSectors(global_avg=98.0, superior=122.0, inferior=126.0, nasal=74.0, temporal=69.0),
        extraction_confidence="confirmed",
    )

    # Biometría
    cd_bio = OCTClinicalData(
        noel_id="GHSI20000101",
        vendor="optopol_revo",
        source_file="GHOST_SILTSPOOK_20000101_130000_OD_BMETR.opt",
        study_date="20000101",
        laterality="R",
        study_type="biometry",
        patient_name="SILTSPOOK^GHOST",
        axial_length_mm=23.45,
        cct_um=545.0,
        k1_mm=7.82,
        k2_mm=7.61,
        extraction_confidence="confirmed",
    )

    def find_values(ds, search_code, found=None):
        """Busca recursivamente valores numéricos por código en ContentSequence."""
        if found is None:
            found = []
        for item in getattr(ds, "ContentSequence", []):
            code_seq = getattr(item, "ConceptNameCodeSequence", [])
            if code_seq and hasattr(code_seq[0], "CodeValue") and code_seq[0].CodeValue == search_code:
                mv = getattr(item, "MeasuredValueSequence", [])
                if mv:
                    found.append(float(getattr(mv[0], "NumericValue", 0)))
            find_values(item, search_code, found)
        return found

    def count_finding_sites(ds, site_code, count=None):
        """Cuenta FindingSite items con código dado."""
        if count is None:
            count = [0]
        for item in getattr(ds, "ContentSequence", []):
            rel = getattr(item, "RelationshipType", "")
            cs = getattr(item, "ConceptNameCodeSequence", [])
            if rel == "HAS CONCEPT MOD" and cs and getattr(cs[0], "CodeValue", "") == "363698007":
                # FindingSite — check child for matching anatomy code
                for child in getattr(item, "ContentSequence", []):
                    ccs = getattr(child, "ConceptCodeSequence", [])
                    if ccs and getattr(ccs[0], "CodeValue", "") == site_code:
                        count[0] += 1
            count_finding_sites(item, site_code, count)
        return count[0]

    with tempfile.TemporaryDirectory() as tmp:
        # ── Test 1: scan macular ──────────────────────────────────────────
        out1 = Path(tmp) / "test_macular_sr.dcm"
        sr1 = build_sr(cd_mac, output_path=out1)

        check(
            "SOPClassUID ComprehensiveSR",
            str(sr1.SOPClassUID)
            in {
                "1.2.840.10008.5.1.4.1.1.88.11",
                "1.2.840.10008.5.1.4.1.1.88.22",
                "1.2.840.10008.5.1.4.1.1.88.33",
                "1.2.840.10008.5.1.4.1.1.88.34",
            },
            str(sr1.SOPClassUID),
        )
        check("PatientID NOEL", sr1.PatientID == "GHSI20000101")
        check("StudyDate correcto", sr1.StudyDate == "20000101")
        check("Archivo guardado", out1.exists())

        sr1r = pydicom.dcmread(str(out1))
        check("Reabrir sin error", True)
        check("PatientID en disco", sr1r.PatientID == "GHSI20000101")
        check("ContentSequence OK", hasattr(sr1r, "ContentSequence") and len(sr1r.ContentSequence) > 0)

        cmt_vals = find_values(sr1r, "57109-1")
        check("CMT 245.5 µm en SR", 245.5 in cmt_vals, f"encontrados: {cmt_vals}")

        etdrs_vals = [v for c in ("57110-9", "57111-7", "57112-5", "57113-3") for v in find_values(sr1r, c)]
        check("ETDRS sectores presentes", len(etdrs_vals) >= 4, f"n={len(etdrs_vals)}")

        rnfl_vals = find_values(sr1r, "MRNFLAVG")
        check("mRNFL global 95.3", 95.3 in rnfl_vals, f"encontrados: {rnfl_vals}")

        gclipl_vals = find_values(sr1r, "MGCIPLAVG")
        check("mGCIPL global 78.0", 78.0 in gclipl_vals, f"encontrados: {gclipl_vals}")

        # ── Test 2: optic nerve (peripapillar RNFL) ───────────────────────
        out2 = Path(tmp) / "test_onh_sr.dcm"
        sr2 = build_sr(cd_onh, output_path=out2)
        sr2r = pydicom.dcmread(str(out2))

        prnfl_vals = [v for c in ("131264", "131265", "131266", "131267", "131268") for v in find_values(sr2r, c)]
        check("pRNFL global 107.0", 107.0 in prnfl_vals, f"encontrados: {prnfl_vals}")
        check("pRNFL sectores S/I/N/T", len(prnfl_vals) >= 4, f"n={len(prnfl_vals)}")

        cd_vals = find_values(sr2r, "247225001")
        check("C/D ratio 0.35", 0.35 in cd_vals, f"encontrados: {cd_vals}")

        vcdr_vals = find_values(sr2r, "370937003")
        check("VCDR 0.28", 0.28 in vcdr_vals, f"encontrados: {vcdr_vals}")

        disc_vals = find_values(sr2r, "DISCAREA")
        check("Disc area 1.872 mm²", 1.872 in disc_vals, f"encontrados: {disc_vals}")

        rim_vals = find_values(sr2r, "RIMAREA")
        check("Rim area 1.412 mm²", 1.412 in rim_vals, f"encontrados: {rim_vals}")

        cup_vals = find_values(sr2r, "CUPVOL")
        check("Cup vol 0.063 mm³", 0.063 in cup_vals, f"encontrados: {cup_vals}")

        # ── Test 3: circle scan pRNFL (Spectralis / Topcon) ──────────────
        out3c = Path(tmp) / "test_circle_sr.dcm"
        sr3c = build_sr(cd_circle, output_path=out3c)
        sr3cr = pydicom.dcmread(str(out3c))

        circle_vals = [v for c in ("131264", "131265", "131266", "131267", "131268") for v in find_values(sr3cr, c)]
        check("circle pRNFL global 98.0", 98.0 in circle_vals, f"encontrados: {circle_vals}")
        check("circle pRNFL sectores S/I/N/T", len(circle_vals) >= 4, f"n={len(circle_vals)}")

        # ── Test 4: biometría ─────────────────────────────────────────────
        out3 = Path(tmp) / "test_bio_sr.dcm"
        sr3 = build_sr(cd_bio, output_path=out3)
        sr3r = pydicom.dcmread(str(out3))

        al_vals = find_values(sr3r, "251692002")
        check("AL 23.45 mm en SR", any(abs(v - 23.45) < 0.01 for v in al_vals), f"encontrados: {al_vals}")

        cct_vals2 = find_values(sr3r, "422162007")
        check("CCT 0.545 mm en SR", any(abs(v - 0.545) < 0.001 for v in cct_vals2), f"encontrados: {cct_vals2}")

        # ── Test 5: SR vacío (fundus sin mediciones) ──────────────────────
        cd_empty = OCTClinicalData(noel_id="GHSI20000101", laterality="R", study_type="fundus", source_file="test.opt")
        sr4 = build_sr(cd_empty)
        check("SR vacío sin excepción", str(sr4.SOPClassUID).startswith("1.2.840"))

    print(f"\n{'══ TODOS LOS TESTS PASARON ══' if errors == 0 else f'══ {errors} FALLARON ══'}\n")
    sys.exit(0 if errors == 0 else 1)
