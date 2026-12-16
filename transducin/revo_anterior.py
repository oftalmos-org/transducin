# SPDX-License-Identifier: Apache-2.0
"""Biometría y topografía corneal del Revo leídas de los chunks del `.opt`.

Biometría (archivos BMETR; cada `.opt` trae las tomas del ojo del archivo):

- ``S0``…``S9``: una toma cada uno. Byte 0 = toma válida (el equipo la usa en el promedio). Luego 5 × (float64 +
  byte de marca): fila de la córnea anterior, córnea posterior, cristalino anterior, cristalino posterior y retina,
  cada una en su propia imagen ``T``. 0 o 993 y más = superficie no encontrada (p. ej. cristalino posterior; en un
  ojo con LIO el cristalino anterior suele venir en 0 y el posterior en 993).
- ``CEP``: uint32 con el número de imágenes ``T`` y luego un float32 por imagen: profundidad óptica (mm) de la ventana.
  La posición óptica de una superficie es ``CEP[imagen] − fila × tamaño de píxel``.
- ``BPARAMS`` id 9: tamaño de píxel axial en mm ópticos.
- ``WTW``: 4 puntos (x, y) float32 en píxeles de la imagen de cámara: bordes del limbo y de la pupila. Los del limbo
  están siempre a 138 px (13.6 mm, el valor por defecto del equipo): el WTW no se mide ahí y **no se usa**. Si el
  operador edita WTW o pupila en el equipo, el valor editado no queda en el ``.opt``; la pupila que se lee es la medida.
- ``TOMOSQIR``: uint32 + float32 por imagen: SQI de la ventana de retina. **No es el «QI» del equipo**: un ojo con
  «QI: NG» tiene 0.59 y dos con «QI 4» tienen 0.34–0.38. Se lee solo como dato en la nota; el QI no se reproduce.

Las 31 imágenes ``T`` van en 5 grupos de 6 más una: córnea en T0, T6, …, T30, cristalino anterior y posterior en
T6g+1/T6g+2 (tomas pares) o T6g+5/T6g+4 (tomas impares) y retina en T6g+3. Cada grupo sirve a 2 tomas.

AL, ACD, LT y CCT no usan un índice fijo sino una recta sobre el camino óptico (como los biómetros ópticos, para que
la AL sea comparable con la de ultrasonido); la ACD lleva además un término pequeño en el camino óptico total.
Calibrado con las tomas de 8 ojos fáquicos de 6 pacientes (2026; AL 21.4–29.2 mm, ACD 2.9–4.2 mm, LT 3.4–4.6 mm)
contra la tabla por toma del equipo: AL ≤ 14 µm, ACD ≤ 11 µm, LT ≤ 5 µm, CCT ≤ 1 µm. Con índices fijos la AL se
desviaba hasta 0.23 mm (ojo de 29 mm).

**Pseudofáquicos.** El tipo de ojo (fáquico, LIO acrílica…) lo elige el operador en el equipo y **no queda en el
``.opt``**. En un ojo con LIO el equipo corrige la AL (+0.094 mm en el único caso visto, LIO acrílica) y la recta
fáquica sale corta. Si el cristalino no se encuentra en la mitad de las tomas válidas (``lens_found=False``: LIO o
afaquia) no se dan ACD ni LT, igual que el «---» del equipo, y la AL de las tomas no se usa: falta el tipo de ojo.

Topografía (tipo ``anterior`` con chunk ``TOPOCOREL``): 16 meridianos en los cortes 0–15, cada 11.25°. La escala
axial de la córnea es ``axial_um / 1.369``. Se dan solo Km anterior, K posterior media y CCT, que coinciden con el
equipo; Kf/Ks/eje y excentricidad no se reproducen todavía y no se mandan.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field

import numpy as np

from transducin.revo_opt_reader import _decompress_block

# ── Biometría ─────────────────────────────────────────────────────────────────
BIO_PX_MM_DEFAULT = 0.00372  # tamaño de píxel axial si falta BPARAMS id 9
# Calibrado con 39 tomas válidas de 4 ojos fáquicos de 2 pacientes (26-feb y 26-oct-2026) contra el equipo
AL_OPL_SLOPE = 0.775232  # AL (mm) = AL_OPL_SLOPE × camino óptico córnea→retina (mm) + AL_OPL_OFFSET_MM
AL_OPL_OFFSET_MM = -1.447255
ACD_OPL_SLOPE = (
    0.729226  # ACD (mm) = pendiente × camino óptico córnea→cristalino + ACD_AL_OPL_COEF × camino total + offset
)
ACD_AL_OPL_COEF = 0.002857
ACD_OPL_OFFSET_MM = -0.127255
ACD_AL_OPL_DEFAULT_MM = 31.0
LT_OPL_SLOPE = 0.72292  # LT (mm) = pendiente × camino óptico del cristalino + offset
LT_OPL_OFFSET_MM = -0.14416
CCT_OPL_SLOPE = 0.7449  # CCT (mm) = CCT_OPL_SLOPE × camino óptico de la córnea (mm) + CCT_OPL_OFFSET_MM
CCT_OPL_OFFSET_MM = 0.0096
# QI del equipo ≈ 17.782 × media(TOMOSQIR, TOMOSQIC) − 5.299: ajustado con 12 ojos de 6 pacientes con QI 2 a 10;
# acierta 11 (el otro, por 1) y separa bien los QI ≤ 3 de los ≥ 4 (corte del manual del Revo).
BIO_QI_SLOPE = 17.782
BIO_QI_OFFSET = -5.299
BIO_QI_MIN = 4
ROW_NOT_FOUND = 993.0  # fila ≥ este valor: superficie no encontrada
# Escala deducida (no leída del archivo) de la imagen de cámara: pupila 6.41 mm vs 6.4 del equipo (26-oct-2026)
WTW_MM_PER_PX = 0.0986

# ── Topografía ────────────────────────────────────────────────────────────────
TOPO_CORNEA_INDEX = 1.369  # índice para la escala axial de la córnea
KERATOMETRIC_INDEX_DIFF = 337.5  # K (D) = 337.5 / R (mm), índice queratométrico 1.3375
POSTERIOR_INDEX_DIFF = -40.0  # K posterior (D) = (1.336 − 1.376) × 1000 / R (mm)
TOPO_MERIDIANS = 16  # mínimo de meridianos (el Revo hace 16 o 26 según el modo)
TOPO_EXTRA_ROWS = 2  # las 2 últimas filas de TOP/BOTTOM no son meridianos (cortes de referencia casi planos)
TOPO_FIT_HALF_MM = 1.5  # círculo ajustado en la zona central de 3 mm
TOPO_CCT_HALF_COLS = 5


def _payload(data: bytes, chunks: dict[str, dict], name: str) -> bytes | None:
    c = chunks.get(name)
    if not c:
        return None
    raw = data[c["offset"] : c["offset"] + c["real_size"]]
    return _decompress_block(raw) or raw


def parse_custom_params(data: bytes, chunks: dict[str, dict]) -> dict[str, str]:
    """``CUSTOMPARAMS``: uint32 cantidad y luego pares (uint32 largo, clave ASCII, uint32 largo, valor ASCII)."""
    d = _payload(data, chunks, "CUSTOMPARAMS")
    out: dict[str, str] = {}
    if not d or len(d) < 4:
        return out
    (n,) = struct.unpack_from("<I", d, 0)
    off = 4
    try:
        for _ in range(n):
            (lk,) = struct.unpack_from("<I", d, off)
            key = d[off + 4 : off + 4 + lk].decode("ascii")
            off += 4 + lk
            (lv,) = struct.unpack_from("<I", d, off)
            val = d[off + 4 : off + 4 + lv].decode("ascii")
            off += 4 + lv
            out[key] = val
    except (struct.error, UnicodeDecodeError):
        pass
    return out


def read_bparam(data: bytes, chunks: dict[str, dict], param_id: int) -> float | None:
    """``BPARAMS``: registros de 8 bytes (uint16 id, uint16 tipo, valor de 4 bytes). Tipo 0x2400 = float32."""
    d = _payload(data, chunks, "BPARAMS")
    if not d:
        return None
    for off in range(0, len(d) - 7, 8):
        pid, typ = struct.unpack_from("<HH", d, off)
        if pid == param_id and typ == 0x2400:
            return float(struct.unpack_from("<f", d, off + 4)[0])
    return None


def read_cep(data: bytes, chunks: dict[str, dict]) -> list[float] | None:
    d = _payload(data, chunks, "CEP")
    if not d or len(d) < 4:
        return None
    (n,) = struct.unpack_from("<I", d, 0)
    if n == 0 or len(d) < 4 + 4 * n:
        return None
    return [float(v) for v in struct.unpack_from(f"<{n}f", d, 4)]


def read_take(data: bytes, chunks: dict[str, dict], i: int) -> tuple[bool, list[float]] | None:
    d = _payload(data, chunks, f"S{i}")
    if not d or len(d) < 1 + 9 * 5:
        return None
    rows = [float(struct.unpack_from("<d", d, 1 + 9 * k)[0]) for k in range(5)]
    return bool(d[0]), rows


def take_images(i: int) -> tuple[int, int, int, int]:
    """Imágenes ``T`` de la toma ``i``: (córnea, cristalino anterior, cristalino posterior, retina)."""
    g = i // 2
    cornea = 6 * ((i + 1) // 2)
    if i % 2 == 0:
        lens_ant, lens_post = 6 * g + 1, 6 * g + 2
    else:
        lens_ant, lens_post = 6 * g + 5, 6 * g + 4
    return cornea, lens_ant, lens_post, 6 * g + 3


@dataclass
class BiometryTake:
    index: int
    valid: bool
    al_mm: float | None
    acd_mm: float | None
    lt_mm: float | None
    cct_um: float | None


@dataclass
class BiometrySummary:
    takes: list[BiometryTake] = field(default_factory=list)
    n_valid: int = 0
    al_mm: float | None = None
    al_sd_mm: float | None = None
    acd_mm: float | None = None
    acd_sd_mm: float | None = None
    lt_mm: float | None = None
    lt_sd_mm: float | None = None
    cct_um: float | None = None
    cct_sd_um: float | None = None
    wtw_mm: float | None = None  # no se llena: el .opt solo trae el valor por defecto (ver docstring del módulo)
    pupil_mm: float | None = None
    retina_sqi_min: float | None = None
    qi: int | None = None  # QI estimado (0–10) a partir de TOMOSQIR y TOMOSQIC
    lens_found: bool = True  # cristalino en ≥ la mitad de las tomas válidas; False = LIO o afaquia


def _found(v: float) -> bool:
    return math.isfinite(v) and 0 < v < ROW_NOT_FOUND


def compute_take(
    i: int,
    valid: bool,
    rows: list[float],
    cep: list[float],
    px_mm: float,
) -> BiometryTake | None:
    """AL, ACD, LT y CCT de una toma. ``None`` si sus imágenes no están en ``CEP``."""
    imgs = take_images(i)
    if max(imgs) >= len(cep):
        return None
    c_img, la_img, lp_img, r_img = imgs
    ca, cp, la, lp, ret = rows

    def pos(img: int, row: float) -> float:
        return cep[img] - row * px_mm

    al = AL_OPL_SLOPE * (pos(c_img, ca) - pos(r_img, ret)) + AL_OPL_OFFSET_MM if _found(ca) and _found(ret) else None
    acd = None
    if _found(ca) and _found(la):
        acd = ACD_OPL_SLOPE * (pos(c_img, ca) - pos(la_img, la)) + ACD_OPL_OFFSET_MM
        # sin retina en la toma se usa un camino total típico (31 mm ≈ AL 22.6 mm): error ≤ 0.01 mm
        acd += ACD_AL_OPL_COEF * ((pos(c_img, ca) - pos(r_img, ret)) if _found(ret) else ACD_AL_OPL_DEFAULT_MM)
    lt = LT_OPL_SLOPE * (pos(la_img, la) - pos(lp_img, lp)) + LT_OPL_OFFSET_MM if _found(la) and _found(lp) else None
    cct = (CCT_OPL_SLOPE * (cp - ca) * px_mm + CCT_OPL_OFFSET_MM) * 1000.0 if _found(ca) and _found(cp) else None
    return BiometryTake(i, valid, al, acd, lt, cct)


def _mean_sd(values: list[float | None], min_found: int = 1) -> tuple[float | None, float | None]:
    v = [x for x in values if x is not None]
    if not v or len(v) < min_found:
        return None, None
    mean = float(np.mean(v))
    sd = float(np.std(v, ddof=1)) if len(v) >= 2 else None
    return mean, sd


def summarize_takes(takes: list[BiometryTake]) -> BiometrySummary:
    """Promedio y SD muestral sobre las tomas válidas.

    ACD y LT solo si el cristalino se encontró en al menos la mitad de las tomas válidas (si no, el equipo los da como
    «---» o incierto). LT en menos tomas que ACD es normal en fáquicos (cristalino posterior poco visible).
    """
    ok = [t for t in takes if t.valid]
    s = BiometrySummary(takes=takes, n_valid=len(ok))
    half = max(1, math.ceil(len(ok) / 2))
    s.al_mm, s.al_sd_mm = _mean_sd([t.al_mm for t in ok])
    s.acd_mm, s.acd_sd_mm = _mean_sd([t.acd_mm for t in ok], half)
    s.lt_mm, s.lt_sd_mm = _mean_sd([t.lt_mm for t in ok], half)
    s.lens_found = not ok or s.acd_mm is not None
    s.cct_um, s.cct_sd_um = _mean_sd([t.cct_um for t in ok])
    return s


def read_wtw(data: bytes, chunks: dict[str, dict]) -> tuple[float | None, float | None]:
    """WTW y pupila (mm): distancias horizontales entre los puntos 0–1 (limbo) y 2–3 (pupila)."""
    d = _payload(data, chunks, "WTW")
    if not d or len(d) < 32:
        return None, None
    p = struct.unpack_from("<8f", d, 0)

    def dist(a: int, b: int) -> float | None:
        x0, y0, x1, y1 = p[2 * a], p[2 * a + 1], p[2 * b], p[2 * b + 1]
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            return None
        mm = math.hypot(x1 - x0, y1 - y0) * WTW_MM_PER_PX
        return mm if mm > 0 else None

    return dist(0, 1), dist(2, 3)


def extract_biometry(data: bytes, chunks: dict[str, dict]) -> BiometrySummary | None:
    """Tomas de biometría del ojo del archivo. ``None`` si no hay ``CEP`` ni tomas."""
    cep = read_cep(data, chunks)
    if not cep:
        return None
    px = read_bparam(data, chunks, 9) or BIO_PX_MM_DEFAULT
    takes: list[BiometryTake] = []
    for i in range(10):
        t = read_take(data, chunks, i)
        if t is None:
            continue
        take = compute_take(i, t[0], t[1], cep, px)
        if take is not None:
            takes.append(take)
    if not takes:
        return None
    s = summarize_takes(takes)
    _wtw_default, s.pupil_mm = read_wtw(data, chunks)
    s.retina_sqi_min = read_retina_sqi_min(data, chunks)
    r, c = _sqi_mean(data, chunks, "TOMOSQIR"), _sqi_mean(data, chunks, "TOMOSQIC")
    if r is not None and c is not None:
        s.qi = int(min(10, max(0, round(BIO_QI_SLOPE * (r + c) / 2 + BIO_QI_OFFSET))))
    return s


def _sqi_mean(data: bytes, chunks: dict[str, dict], name: str) -> float | None:
    d = _payload(data, chunks, name)
    if not d or len(d) < 8:
        return None
    (n,) = struct.unpack_from("<I", d, 0)
    if n == 0 or len(d) < 4 + 4 * n:
        return None
    vals = [v for v in struct.unpack_from(f"<{n}f", d, 4) if math.isfinite(v) and v > 0]
    return sum(vals) / len(vals) if vals else None


def read_retina_sqi_min(data: bytes, chunks: dict[str, dict]) -> float | None:
    """Mínimo de ``TOMOSQIR`` (SQI de las ventanas de retina), o ``None``."""
    d = _payload(data, chunks, "TOMOSQIR")
    if not d or len(d) < 8:
        return None
    (n,) = struct.unpack_from("<I", d, 0)
    if n == 0 or len(d) < 4 + 4 * n:
        return None
    vals = [v for v in struct.unpack_from(f"<{n}f", d, 4) if math.isfinite(v) and v > 0]
    return min(vals) if vals else None


# ── Topografía ────────────────────────────────────────────────────────────────
def _circle_radius(x: np.ndarray, z: np.ndarray) -> float | None:
    if len(x) < 10:
        return None
    A = np.column_stack([x, z, np.ones_like(x)])
    (d, e, f), *_ = np.linalg.lstsq(A, -(x**2 + z**2), rcond=None)
    r2 = d**2 / 4 + e**2 / 4 - f
    return float(np.sqrt(r2)) if r2 > 0 else None


def topography_meridians(n_rows: int) -> int:
    """Meridianos de una topografía con ``n_rows`` filas en TOP/BOTTOM (0 si no alcanza el mínimo)."""
    n = n_rows - TOPO_EXTRA_ROWS
    return n if n >= TOPO_MERIDIANS else 0


@dataclass
class TopographyResult:
    km_d: float | None = None
    kpost_d: float | None = None
    cct_um: float | None = None
    n_meridians: int = 0


def compute_topography(top: np.ndarray, bottom: np.ndarray, axial_um: float, lateral_um: float) -> TopographyResult:
    """Km anterior, K posterior media y CCT de los meridianos (filas = cortes, columnas = A-scans).

    El Revo guarda N meridianos equiespaciados en 180° (16 o 26) seguidos de 2 cortes que no son meridianos:
    se usan las primeras ``filas − 2``. Km = promedio de 337.5 / R de un círculo ajustado a |x| ≤ 1.5 mm de cada
    meridiano (con meridianos equiespaciados, el promedio es el término constante del ajuste sinusoidal). Usar
    sólo una parte de los meridianos sesga Km hacia los que cubre. La escala axial es ``axial_um / 1.369``.
    """
    n_a = top.shape[1]
    x = (np.arange(n_a) - (n_a - 1) / 2) * lateral_um / 1000.0
    scale = axial_um / 1000.0 / TOPO_CORNEA_INDEX
    central = np.abs(x) <= TOPO_FIT_HALF_MM
    c = n_a // 2
    n_mer = topography_meridians(top.shape[0])
    ka, kp, cct = [], [], []
    for k in range(n_mer):
        v = (top[k] > 0) & central
        r = _circle_radius(x[v], top[k][v] * scale)
        if r:
            ka.append(KERATOMETRIC_INDEX_DIFF / r)
        vb = (bottom[k] > 0) & central
        rb = _circle_radius(x[vb], bottom[k][vb] * scale)
        if rb:
            kp.append(POSTERIOR_INDEX_DIFF / rb)
        seg_t = top[k, c - TOPO_CCT_HALF_COLS : c + TOPO_CCT_HALF_COLS]
        seg_b = bottom[k, c - TOPO_CCT_HALF_COLS : c + TOPO_CCT_HALF_COLS]
        if (seg_t > 0).all() and (seg_b > 0).all():
            cct.append(float((seg_b - seg_t).mean()) * axial_um / TOPO_CORNEA_INDEX)
    res = TopographyResult(n_meridians=len(ka))
    if n_mer and len(ka) == n_mer:
        res.km_d = float(np.mean(ka))
    if n_mer and len(kp) == n_mer:
        res.kpost_d = float(np.mean(kp))
    if cct:
        res.cct_um = float(np.median(cct))
    return res


# ── Queratometría (Kf / Ks / eje) desde la topografía ─────────────────────────
# El ancho del barrido crece con la profundidad (haz en abanico): sin corregirlo, la K sale de más en córneas que
# quedan hondas en la imagen (+3…+5 D a 2.5 mm) y de menos en las que quedan arriba. x real = x · (1 + (z − z0) / L).
# Calibrado contra la SimK de 10 ojos en pantalla del Revo (16 y 26 meridianos): Km dentro de ±0.6 D, eje ±10°;
# Kf/Ks ±1 D (dejando un ojo fuera: rms 0.50 D). Por eso Kf/Ks no salen en el SR salvo con interruptor.
KERATO_SCALE_L_MM = 28.9
KERATO_SCALE_Z0_MM = 0.47
KERATO_AXIAL_INDEX = 1.351
KERATO_FIT_HALF_MM = 1.91


@dataclass
class KeratometryResult:
    kf_d: float  # K plana (D)
    ks_d: float  # K curva (D)
    km_d: float  # (Kf + Ks) / 2
    flat_axis_deg: float  # eje de la K plana, TABO 0–180
    n_meridians: int


def compute_keratometry(top: np.ndarray, axial_um: float, lateral_um: float) -> KeratometryResult | None:
    """Kf, Ks, eje plano y Km de la superficie anterior: círculo por meridiano y 2.º armónico sobre todos.

    K(θ) = a + b·cos 2θ + c·sin 2θ con θ_k = 180°·k / N; los meridianos se recorren en sentido horario (TABO).
    """
    n = topography_meridians(top.shape[0])
    if not n:
        return None
    n_a = top.shape[1]
    u = (np.arange(n_a) - (n_a - 1) / 2) * lateral_um / 1000.0
    scale = axial_um / 1000.0 / KERATO_AXIAL_INDEX
    ks = []
    for k in range(n):
        v = top[k] > 0
        z = top[k][v] * scale
        x = u[v] * (1 + (z - KERATO_SCALE_Z0_MM) / KERATO_SCALE_L_MM)
        c = np.abs(x) <= KERATO_FIT_HALF_MM
        r = _circle_radius(x[c], z[c])
        if not r:
            return None
        ks.append(KERATOMETRIC_INDEX_DIFF / r)
    th = np.pi * np.arange(n) / n
    A = np.column_stack([np.ones(n), np.cos(2 * th), np.sin(2 * th)])
    (m, a, b), *_ = np.linalg.lstsq(A, np.array(ks), rcond=None)
    amp = float(np.hypot(a, b))
    steep = (math.degrees(math.atan2(b, a)) / 2) % 180
    flat_axis = (180 - (steep + 90)) % 180
    return KeratometryResult(float(m - amp), float(m + amp), float(m), float(flat_axis), n)


def topography_tqf(data: bytes, chunks: dict[str, dict]) -> int | None:
    """``TopoTQF`` de ``CUSTOMPARAMS``: 1 = Ok, 2 = «!» en el equipo."""
    v = parse_custom_params(data, chunks).get("TopoTQF")
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None
