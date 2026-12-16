# SPDX-License-Identifier: Apache-2.0
"""Vista «Ganglionar» del Revo: anillo elíptico 0.5×0.6–2.0×2.4 mm, 6 sectores, promedio y mínimo."""

import numpy as np
import pytest

from transducin.clinical_data import GanglionGrid, OCTClinicalData
from transducin.revo_opt_reader import compute_ganglion_grid
from transducin.sr_builder import build_sr

N = 400
PARAMS = {"axial_um": 2.0, "lateral_um": 15.0, "scan_width_mm": N * 15.0 / 1000.0}
C = N / 2.0


def _grid(laterality, thickness_fn):
    b, a = np.mgrid[0:N, 0:N].astype(float)
    db, da = (b - C) * 15.0, (a - C) * 15.0
    x_nasal = da if laterality == "R" else -da  # Revo validado (ADR-033): A crece hacia nasal en OD
    angle = np.degrees(np.arctan2(-db, x_nasal)) % 360.0  # 0 = nasal, 90 = superior
    th = thickness_fn(db, da, angle)
    inner = np.full((N, N), 50.0, dtype=np.float32)
    outer = inner + (th / PARAMS["axial_um"]).astype(np.float32)
    return compute_ganglion_grid(inner, outer, PARAMS, laterality, center=(C, C))


@pytest.mark.parametrize("laterality", ["R", "L"])
def test_superonasal_sector_follows_the_eye(laterality):
    g = _grid(laterality, lambda b, a, ang: np.where((ang >= 0) & (ang < 60), 90.0, 40.0))
    assert g.SN == pytest.approx(90.0, abs=1.0)
    assert g.hemi_superior > g.hemi_inferior + 10
    for k in ("S", "IN", "I", "IT", "ST"):
        assert getattr(g, k) == pytest.approx(40.0, abs=1.0)


def test_fovea_and_outside_the_ellipse_do_not_count():
    def fn(b, a, ang):
        e_in = (b / 500.0) ** 2 + (a / 600.0) ** 2
        e_out = (b / 2000.0) ** 2 + (a / 2400.0) ** 2
        return np.where(e_in < 1, 5.0, np.where(e_out >= 1, 250.0, 35.0))

    g = _grid("R", fn)
    assert g.average == pytest.approx(35.0, abs=0.5)
    assert g.minimum == pytest.approx(35.0, abs=0.5)


def test_minimum_is_the_thin_spot():
    g = _grid("R", lambda b, a, ang: np.where((np.abs(b) < 300) & (a > 900) & (a < 1300), 13.0, 40.0))
    assert g.minimum == pytest.approx(13.0, abs=1.0)
    assert g.average > 38


def _codes(sr):
    found = {}

    def walk(seq):
        for item in seq:
            if "ConceptNameCodeSequence" in item and "MeasuredValueSequence" in item:
                found[item.ConceptNameCodeSequence[0].CodeValue] = float(item.MeasuredValueSequence[0].NumericValue)
            if "ContentSequence" in item:
                walk(item.ContentSequence)

    walk(sr.ContentSequence)
    return found


@pytest.mark.parametrize("study_type", ["macular", "wide_3d"])
def test_sr_carries_the_three_ganglion_maps(study_type):
    data = OCTClinicalData(
        noel_id="XXXX20000101",
        vendor="optopol_revo",
        laterality="R",
        study_type=study_type,
        study_date="20260226",
        cmt_um=287.0,
        mrnfl_grid=GanglionGrid(
            average=35.0,
            minimum=13.0,
            S=40.0,
            SN=43.0,
            IN=44.0,
            I=38.0,
            IT=23.0,
            ST=23.0,
            hemi_superior=34.0,
            hemi_inferior=37.0,
        ),
        gcipl_grid=GanglionGrid(average=97.0, minimum=68.0, S=99.0),
        gcc_grid=GanglionGrid(average=131.0, minimum=93.0, SN=141.0),
    )
    found = _codes(build_sr(data))
    assert found["MRNFLAVG"] == 35.0 and found["MRNFLMIN"] == 13.0
    assert found["MRNFLHEMS"] == 34.0 and found["MRNFLHEMI"] == 37.0
    assert found["MRNFLGSN"] == 43.0 and found["MRNFLGIT"] == 23.0
    assert found["MGCIPLAVG"] == 97.0 and found["MGCIPLMIN"] == 68.0 and found["MGCIPLGS"] == 99.0
    assert found["MGCCAVG"] == 131.0 and found["MGCCGSN"] == 141.0
    assert all(len(code) <= 16 for code in found)
    # ya no se mandan los 4 cuadrantes viejos del Revo
    assert not {"MRNFLSUP", "MRNFLNAS", "MGCIPLSUP"} & set(found)


def test_sr_carries_layer_grids_and_min_max():
    from transducin.clinical_data import ETDRSGrid

    total = ETDRSGrid(C=287.0, S1=369.0, minimum={"C": 231.0, "S1": 332.0}, maximum={"C": 340.0})
    ez = ETDRSGrid(C=65.0, S1=60.0, N1=61.0, I1=60.0, T1=61.0, minimum={"C": 62.0})
    data = OCTClinicalData(
        noel_id="XXXX20000101",
        vendor="optopol_revo",
        laterality="R",
        study_type="macular",
        study_date="20260226",
        cmt_um=287.0,
        etdrs_grid=total,
        inner_retina_grid=ETDRSGrid(C=80.0, S1=186.0),
        outer_retina_grid=ETDRSGrid(C=207.0, S1=185.0),
        ezrpe_grid=ez,
    )
    found = _codes(build_sr(data))
    assert found["57109-1"] == 287.0  # promedio total sigue en LOINC
    assert found["RETMINC"] == 231.0 and found["RETMAXC"] == 340.0 and found["RETMINS1"] == 332.0
    assert "RETC" not in found  # el promedio total no se duplica con código privado
    assert found["IRETC"] == 80.0 and found["ORETS1"] == 185.0
    assert found["EZRPEC"] == 65.0 and found["EZRPEMINC"] == 62.0
    assert all(len(code) <= 16 for code in found)
