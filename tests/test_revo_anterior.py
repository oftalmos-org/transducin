# SPDX-License-Identifier: Apache-2.0
"""Biometría por toma y topografía del Revo con datos sintéticos (sin archivos reales)."""

import math
import struct
import zlib

import numpy as np
import pytest

from transducin import revo_anterior as ra
from transducin.clinical_data import OCTClinicalData
from transducin.opt_extractor import _apply_biometry_takes, _keratometry_radius_mm
from transducin.sr_builder import build_sr

PX = 0.00372


def _opt(payloads: dict[str, bytes]) -> tuple[bytes, dict[str, dict]]:
    """Arma bytes y tabla de chunks como los de parse_opt_chunks (bloques zlib con prefijo)."""
    data = b""
    chunks = {}
    for name, payload in payloads.items():
        comp = zlib.compress(payload)
        block = b"\x01" + struct.pack("<I", len(comp)) + comp
        chunks[name] = {"offset": len(data), "real_size": len(block)}
        data += block
    return data, chunks


def _take(valid: bool, rows: list[float]) -> bytes:
    return bytes([int(valid)]) + b"".join(struct.pack("<d", r) + b"\x01" for r in rows) + b"\x00\x00\x00"


# Ojo sintético: posiciones ópticas (mm) de cada superficie, n de grupo conocidos
CORNEA_OPT = 42.0
AL, ACD, LT, CCT_MM = 24.0, 3.5, 4.0, 0.55


def _synthetic_eye():
    cep = [0.0] * 31
    rows = []
    for i in range(10):
        c, la, lp, r = ra.take_images(i)
        cct_opt = (CCT_MM - ra.CCT_OPL_OFFSET_MM) / ra.CCT_OPL_SLOPE
        ca_row, cp_row, la_row, lp_row, r_row = 100.0, 100.0 + cct_opt / PX, 200.0, 300.0, 400.0
        cep[c] = CORNEA_OPT + ca_row * PX
        al_opt = (AL - ra.AL_OPL_OFFSET_MM) / ra.AL_OPL_SLOPE
        acd_opt = (ACD - ra.ACD_OPL_OFFSET_MM - ra.ACD_AL_OPL_COEF * al_opt) / ra.ACD_OPL_SLOPE
        lt_opt = (LT - ra.LT_OPL_OFFSET_MM) / ra.LT_OPL_SLOPE
        cep[la] = CORNEA_OPT - acd_opt + la_row * PX
        cep[lp] = CORNEA_OPT - acd_opt - lt_opt + lp_row * PX
        cep[r] = CORNEA_OPT - (AL - ra.AL_OPL_OFFSET_MM) / ra.AL_OPL_SLOPE + r_row * PX
        rows.append([ca_row, cp_row, la_row, lp_row, r_row])
    return cep, rows


def test_take_images_follow_the_5_groups_of_6():
    assert ra.take_images(0) == (0, 1, 2, 3)
    assert ra.take_images(1) == (6, 5, 4, 3)
    assert ra.take_images(2) == (6, 7, 8, 9)
    assert ra.take_images(9) == (30, 29, 28, 27)


def test_compute_take_recovers_al_acd_lt_cct():
    cep, rows = _synthetic_eye()
    for i in range(10):
        t = ra.compute_take(i, True, rows[i], cep, PX)
        assert math.isclose(t.al_mm, AL, abs_tol=1e-6)
        assert math.isclose(t.acd_mm, ACD, abs_tol=1e-6)
        assert math.isclose(t.lt_mm, LT, abs_tol=1e-6)
        assert math.isclose(t.cct_um, CCT_MM * 1000, abs_tol=1e-3)


def test_missing_lens_posterior_gives_no_lt():
    cep, rows = _synthetic_eye()
    rows[0][3] = 993.0
    t = ra.compute_take(0, True, rows[0], cep, PX)
    assert t.lt_mm is None
    assert t.al_mm is not None and t.acd_mm is not None


def test_summary_uses_only_valid_takes():
    takes = [
        ra.BiometryTake(0, True, 25.0, 4.0, 3.8, 560.0),
        ra.BiometryTake(1, True, 25.2, 4.2, None, 562.0),
        ra.BiometryTake(2, False, 30.0, 9.0, 9.0, 900.0),
    ]
    s = ra.summarize_takes(takes)
    assert s.n_valid == 2
    assert math.isclose(s.al_mm, 25.1)
    assert math.isclose(s.al_sd_mm, np.std([25.0, 25.2], ddof=1))
    assert s.lt_mm == 3.8 and s.lt_sd_mm is None  # una sola toma con LT: sin SD


def test_extract_biometry_reads_chunks():
    cep, rows = _synthetic_eye()
    payloads = {"CEP": struct.pack("<I", 31) + struct.pack("<31f", *cep)}
    for i in range(10):
        payloads[f"S{i}"] = _take(i != 3, rows[i])
    # BPARAMS: registros de 8 bytes, id 9 float32
    payloads["BPARAMS"] = struct.pack("<HHI", 1, 0x1400, 2) + struct.pack("<HHf", 9, 0x2400, PX)
    payloads["WTW"] = struct.pack("<8f", 179.0, 240.0, 317.0, 240.0, 217.93, 240.0, 278.07, 240.0)
    data, chunks = _opt(payloads)
    s = ra.extract_biometry(data, chunks)
    assert s.n_valid == 9
    # CEP es float32: tolerancia de micras
    assert math.isclose(s.al_mm, AL, abs_tol=0.002)
    assert math.isclose(s.acd_mm, ACD, abs_tol=0.002)
    assert math.isclose(s.lt_mm, LT, abs_tol=0.002)
    assert s.wtw_mm is None  # valor por defecto del equipo: no se usa
    assert math.isclose(s.pupil_mm, 5.93, abs_tol=0.01)


def test_wtw_nan_gives_none():
    data, chunks = _opt({"WTW": struct.pack("<8f", *[float("nan")] * 8)})
    assert ra.read_wtw(data, chunks) == (None, None)


def test_custom_params_and_tqf():
    def kv(k, v):
        return struct.pack("<I", len(k)) + k.encode() + struct.pack("<I", len(v)) + v.encode()

    payload = struct.pack("<I", 2) + kv("TopoCI", "87") + kv("TopoTQF", "2")
    data, chunks = _opt({"CUSTOMPARAMS": payload})
    assert ra.parse_custom_params(data, chunks) == {"TopoCI": "87", "TopoTQF": "2"}
    assert ra.topography_tqf(data, chunks) == 2


def _sphere_rows(radius_mm, apex_row, n_a, lateral_um, axial_um):
    x = (np.arange(n_a) - (n_a - 1) / 2) * lateral_um / 1000.0
    sag = radius_mm - np.sqrt(np.clip(radius_mm**2 - x**2, 0, None))
    return apex_row + sag / (axial_um / 1000.0 / ra.TOPO_CORNEA_INDEX)


def test_topography_of_a_sphere():
    n_a, lateral, axial = 1024, 8000 / 1024, 3.724
    top = np.tile(_sphere_rows(7.8, 100.0, n_a, lateral, axial), (18, 1))
    bottom = np.tile(_sphere_rows(6.5, 100.0 + 550 / (axial / ra.TOPO_CORNEA_INDEX), n_a, lateral, axial), (18, 1))
    res = ra.compute_topography(top, bottom, axial, lateral)
    assert math.isclose(res.km_d, 337.5 / 7.8, abs_tol=0.01)
    assert math.isclose(res.kpost_d, -40 / 6.5, abs_tol=0.01)
    assert math.isclose(res.cct_um, 550, abs_tol=1.0)


def _toric_rows(n_mer, km, amp, n_a, lateral, axial):
    """n_mer meridianos equiespaciados en 180° con K = km + amp·cos 2θ, más 2 cortes planos al final."""
    rows = [
        _sphere_rows(337.5 / (km + amp * math.cos(2 * math.pi * k / n_mer)), 100.0, n_a, lateral, axial)
        for k in range(n_mer)
    ]
    rows += [np.full(n_a, 100.0)] * ra.TOPO_EXTRA_ROWS
    return np.array(rows)


def test_topography_uses_all_26_meridians():
    n_a, lateral, axial = 1024, 8000 / 1024, 3.724
    top = _toric_rows(26, 44.0, 2.0, n_a, lateral, axial)
    bottom = top + 550 / (axial / ra.TOPO_CORNEA_INDEX)
    res = ra.compute_topography(top, bottom, axial, lateral)
    assert res.n_meridians == 26
    # Con sólo los 16 primeros (≈110°) saldría ≈ 44.9 D.
    assert math.isclose(res.km_d, 44.0, abs_tol=0.05)


def test_topography_16_meridians_and_too_few_rows():
    n_a, lateral, axial = 1024, 8000 / 1024, 3.724
    top = _toric_rows(16, 43.0, 1.5, n_a, lateral, axial)
    res = ra.compute_topography(top, top + 100, axial, lateral)
    assert res.n_meridians == 16 and math.isclose(res.km_d, 43.0, abs_tol=0.05)
    assert ra.topography_meridians(17) == 0
    assert ra.compute_topography(top[:17], top[:17] + 100, axial, lateral).km_d is None


def test_keratometry_from_myopi_accepts_radius_or_power():
    assert _keratometry_radius_mm(None) is None
    assert _keratometry_radius_mm(7.8) == 7.8
    assert math.isclose(_keratometry_radius_mm(43.27), 337.5 / 43.27)
    assert _keratometry_radius_mm(0.0) is None


def _codes(sr) -> dict[str, list[tuple[float, str]]]:
    found: dict[str, list[tuple[float, str]]] = {}

    def walk(seq):
        for item in seq:
            if "ConceptNameCodeSequence" in item and "MeasuredValueSequence" in item:
                mv = item.MeasuredValueSequence[0]
                found.setdefault(item.ConceptNameCodeSequence[0].CodeValue, []).append(
                    (float(mv.NumericValue), mv.MeasurementUnitsCodeSequence[0].CodeValue)
                )
            if "ContentSequence" in item:
                walk(item.ContentSequence)

    walk(sr.ContentSequence)
    return found


def _bio_cd(**extra) -> OCTClinicalData:
    return OCTClinicalData(
        noel_id="XXXX20000101", laterality="R", study_type="biometry", study_date="20260101", **extra
    )


def test_biometry_sr_has_takes_fields_with_units():
    cd = _bio_cd(axial_length_mm=25.13, cct_um=569.0)
    s = ra.summarize_takes(
        [ra.BiometryTake(0, True, 25.1, 4.1, 3.8, 568.0), ra.BiometryTake(1, True, 25.2, 4.2, 3.9, 570.0)]
    )
    s.wtw_mm, s.pupil_mm = 13.6, None
    _apply_biometry_takes(cd, s)
    found = _codes(build_sr(cd))
    assert found["251692002"] == [(25.13, "mm")]  # AL de MYOPI, no el promedio de tomas
    assert found["363948008"][0][1] == "mm" and math.isclose(found["363948008"][0][0], 4.15)
    assert found["370959001"][0][1] == "mm"
    assert "251713001" not in found  # el WTW del .opt es el valor por defecto del equipo: no se manda
    assert "PUPILD" not in found
    assert found["CCTSD"][0][1] == "um"
    assert found["BIONSCANS"] == [(2.0, "1")]
    for code in ("ALSD", "ACDSD", "LTSD"):
        assert found[code][0][1] == "mm"


def test_keratometry_goes_out_as_power_in_diopters():
    found = _codes(build_sr(_bio_cd(k1_mm=7.82, k2_mm=7.61)))
    v, unit = found["699664006"][0]
    assert unit == "[diop]" and math.isclose(v, 337.5 / 7.82, abs_tol=1e-3)
    assert found["699662005"][0][1] == "[diop]"


def test_empty_keratometry_is_not_sent():
    found = _codes(build_sr(_bio_cd(axial_length_mm=25.0)))
    assert "699664006" not in found and "699662005" not in found


def _topo_cd(**extra) -> OCTClinicalData:
    return OCTClinicalData(
        noel_id="XXXX20000101", laterality="L", study_type="anterior", study_date="20260101", **extra
    )


@pytest.mark.parametrize("tqf,flagged", [(1, False), (2, True), (None, False)])
def test_topography_group(tqf, flagged):
    from transducin.sr_builder import _SQI_QUALITY_CODE

    sr = build_sr(_topo_cd(topo_km_d=42.87, topo_kpost_d=-6.01, topo_cct_um=559.1, topo_tqf=tqf))
    found = _codes(sr)
    assert found["TOPOKM"] == [(42.87, "[diop]")]
    assert found["TOPOKPOST"] == [(-6.01, "[diop]")]
    assert found["422162007"] == [(0.5591, "mm")]
    for k in ("TOPOKF", "TOPOKS", "TOPOECC"):
        assert k not in found

    def has_quality_flag(seq):
        for item in seq:
            if "ConceptCodeSequence" in item and item.ConceptCodeSequence[0].CodeValue == _SQI_QUALITY_CODE.value:
                return True
            if "ContentSequence" in item and has_quality_flag(item.ContentSequence):
                return True
        return False

    assert has_quality_flag(sr.ContentSequence) is flagged


def test_retina_sqi_is_read_but_does_not_flag_quality():
    # TOMOSQIR no es el QI del equipo (QI 4 con 0.34; QI NG con 0.59): se lee, no marca calidad
    cep, rows = _synthetic_eye()
    payloads = {"CEP": struct.pack("<I", 31) + struct.pack("<31f", *cep)}
    for i in range(10):
        payloads[f"S{i}"] = _take(True, rows[i])
    payloads["TOMOSQIR"] = struct.pack("<I", 20) + struct.pack("<20f", *([0.34] + [0.84] * 19))
    s = ra.extract_biometry(*_opt(payloads))
    assert math.isclose(s.retina_sqi_min, 0.34, abs_tol=1e-6) and s.lens_found
    cd = _bio_cd()
    _apply_biometry_takes(cd, s)
    assert not cd.low_quality and cd.axial_length_mm is not None


def test_no_lens_drops_take_al_acd_lt():
    # Ojo con LIO: cristalino en fila 0 / 993 en todas las tomas
    cep, rows = _synthetic_eye()
    payloads = {"CEP": struct.pack("<I", 31) + struct.pack("<31f", *cep)}
    for i in range(10):
        r = list(rows[i])
        r[2], r[3] = 0.0, 993.0
        payloads[f"S{i}"] = _take(True, r)
    s = ra.extract_biometry(*_opt(payloads))
    assert not s.lens_found and s.al_mm is not None and s.al_sd_mm is not None
    cd = _bio_cd()
    _apply_biometry_takes(cd, s)
    assert cd.axial_length_mm is None and cd.acd_mm is None and cd.lens_thickness_mm is None
    assert cd.axial_length_sd_mm is not None


def test_al_is_linear_in_optical_path_not_a_fixed_index():
    # Dos ojos de 25.13 y 27.24 mm del equipo: la recta los reproduce; un índice fijo no
    for al in (25.13, 27.24):
        opl = (al - ra.AL_OPL_OFFSET_MM) / ra.AL_OPL_SLOPE
        assert math.isclose(ra.AL_OPL_SLOPE * opl + ra.AL_OPL_OFFSET_MM, al)
    ratio = [((al - ra.AL_OPL_OFFSET_MM) / ra.AL_OPL_SLOPE) / al for al in (25.13, 27.24)]
    assert abs(ratio[0] - ratio[1]) > 0.003


def test_no_lens_in_most_takes_gives_no_acd_lt():
    # Ojo con LIO: el equipo no encuentra el cristalino (fila 0 y 993) salvo en una toma
    cep, rows = _synthetic_eye()
    takes = []
    for i in range(10):
        r = list(rows[i])
        if i != 4:
            r[2], r[3] = 0.0, 993.0
        takes.append(ra.compute_take(i, True, r, cep, PX))
    assert takes[0].acd_mm is None and takes[0].lt_mm is None  # fila 0 = no encontrada
    s = ra.summarize_takes(takes)
    assert s.acd_mm is None and s.lt_mm is None
    assert s.al_mm is not None and s.al_sd_mm is not None


def test_biometry_qi_estimate_and_low_quality_flag():
    cep, rows = _synthetic_eye()
    base = {"CEP": struct.pack("<I", 31) + struct.pack("<31f", *cep)}
    for i in range(10):
        base[f"S{i}"] = _take(True, rows[i])
    for r, c, qi in ((0.857, 0.836, 10), (0.348, 0.674, 4), (0.338, 0.539, 2), (0.632, 0.333, 3)):
        payloads = dict(base)
        payloads["TOMOSQIR"] = struct.pack("<I", 20) + struct.pack("<20f", *([r] * 20))
        payloads["TOMOSQIC"] = struct.pack("<I", 20) + struct.pack("<20f", *([c] * 20))
        s = ra.extract_biometry(*_opt(payloads))
        assert s.qi == qi
        cd = _bio_cd()
        _apply_biometry_takes(cd, s)
        assert cd.low_quality is (qi < 4)
