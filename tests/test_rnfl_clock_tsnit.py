# SPDX-License-Identifier: Apache-2.0
"""RNFL peripapilar detallado: 12 horas de reloj, hemisferios, perfil TSNIT y su desviación.

Convenciones (como el reporte del Revo FC130):
  - Horas de reloj vistas como en la foto de fondo: 12 = superior; en OD las 3 son nasal, en OS temporal.
  - Perfil TSNIT por ángulo anatómico: 0 = temporal, 90 = superior, 180 = nasal, 270 = inferior.
"""

import numpy as np
import pytest

from transducin.clinical_data import TSNIT_STEP_DEG, OCTClinicalData, RNFLSectors
from transducin.revo_opt_reader import compute_peripapillary_rnfl
from transducin.sr_builder import build_sr

N = 420
PARAMS = {"axial_um": 3.0, "lateral_um": 10.0, "scan_width_mm": N * 10.0 / 1000.0}  # 10 µm por A y por B
C = N / 2.0


def _ring_volume(laterality: str, thickness_of_theta):
    """Capas TOP/NFL cuyo espesor depende del ángulo anatómico θ (0 = temporal, 90 = superior)."""
    b, a = np.mgrid[0:N, 0:N].astype(float)
    db = (b - C) * 10.0  # B creciente = inferior
    da = (a - C) * 10.0
    # Orientación Revo validada (ADR-033): A crece hacia nasal en OD y hacia temporal en OS
    x_temporal = -da if laterality == "R" else da
    theta = np.degrees(np.arctan2(-db, x_temporal)) % 360.0
    th = thickness_of_theta(theta)
    top = np.full((N, N), 100.0, dtype=np.float32)
    nfl = top + (th / PARAMS["axial_um"]).astype(np.float32)
    return compute_peripapillary_rnfl(nfl, top, PARAMS, laterality=laterality, b_center=C, a_center=C)


def _bump(center_deg, base=80.0, extra=100.0, width=20.0):
    def f(theta):
        d = np.abs((theta - center_deg + 180.0) % 360.0 - 180.0)
        return base + extra * np.exp(-((d / width) ** 2))

    return f


@pytest.mark.parametrize(("laterality", "nasal_hour", "temporal_hour"), [("R", 3, 9), ("L", 9, 3)])
def test_clock_hours_are_seen_as_on_the_fundus_photo(laterality, nasal_hour, temporal_hour):
    s = _ring_volume(laterality, _bump(180.0))  # nasal grueso
    clock = s.clock_hours
    assert len(clock) == 12
    assert int(np.argmax(clock)) + 1 == nasal_hour
    assert clock[temporal_hour - 1] == pytest.approx(80.0, abs=2.0)


@pytest.mark.parametrize("laterality", ["R", "L"])
def test_twelve_oclock_is_superior_in_both_eyes(laterality):
    s = _ring_volume(laterality, _bump(90.0))
    assert int(np.argmax(s.clock_hours)) + 1 == 12
    assert s.clock_hours[5] == pytest.approx(80.0, abs=2.0)  # 6 en punto = inferior
    assert s.hemi_superior > s.hemi_inferior + 15


@pytest.mark.parametrize("laterality", ["R", "L"])
def test_tsnit_profile_starts_temporal_and_goes_through_superior(laterality):
    s = _ring_volume(laterality, _bump(90.0))
    assert len(s.tsnit) == 360 // TSNIT_STEP_DEG
    peak_deg = int(np.argmax(s.tsnit)) * TSNIT_STEP_DEG
    assert peak_deg == 90
    nasal = _ring_volume(laterality, _bump(180.0))
    assert int(np.argmax(nasal.tsnit)) * TSNIT_STEP_DEG == 180


def test_profile_sd_is_zero_for_a_flat_ring_and_grows_with_the_hump():
    flat = _ring_volume("R", lambda theta: np.full_like(theta, 100.0))
    assert flat.profile_sd == pytest.approx(0.0, abs=0.5)
    assert flat.hemi_superior == pytest.approx(100.0, abs=1.0)
    humped = _ring_volume("R", _bump(270.0))
    assert humped.profile_sd > 20


def test_quadrant_and_clock_hour_averages_agree():
    s = _ring_volume("R", _bump(90.0, width=40.0))
    # el cuadrante superior (45-135°) contiene las horas 11, 12 y 1
    sup_hours = np.mean([s.clock_hours[10], s.clock_hours[11], s.clock_hours[0]])
    assert sup_hours == pytest.approx(s.superior, abs=3.0)


def _disc_sr(**rnfl_extra):
    rnfl = RNFLSectors(global_avg=117.0, superior=136.0, inferior=149.0, nasal=94.0, temporal=89.0, **rnfl_extra)
    data = OCTClinicalData(
        noel_id="XXXX20000101",
        vendor="optopol_revo",
        laterality="R",
        study_type="optic_nerve",
        study_date="20260226",
        rnfl=rnfl,
        cup_disc_ratio=0.14,
        sqi_mean=0.95,
    )
    return build_sr(data)


def _codes(sr) -> dict[str, float]:
    found: dict[str, float] = {}

    def walk(seq):
        for item in seq:
            if "ConceptNameCodeSequence" in item and "MeasuredValueSequence" in item:
                found[item.ConceptNameCodeSequence[0].CodeValue] = float(item.MeasuredValueSequence[0].NumericValue)
            if "ContentSequence" in item:
                walk(item.ContentSequence)

    walk(sr.ContentSequence)
    return found


def test_sr_carries_clock_hours_hemispheres_sd_and_tsnit():
    clock = [129.0, 124.0, 79.0, 79.0, 108.0, 149.0, 189.0, 97.0, 65.0, 106.0, 145.0, 135.0]
    tsnit = [float(60 + i) for i in range(360 // TSNIT_STEP_DEG)]
    found = _codes(_disc_sr(hemi_superior=120.0, hemi_inferior=115.0, clock_hours=clock, tsnit=tsnit, profile_sd=38.0))
    assert found["RNFLCLK12"] == 135.0 and found["RNFLCLK03"] == 79.0
    assert found["RNFLHEMSUP"] == 120.0 and found["RNFLHEMINF"] == 115.0
    assert found["RNFLSD"] == 38.0
    assert found["RNFLTSNIT000"] == 60.0
    assert found[f"RNFLTSNIT{90:03d}"] == 60.0 + 90 // TSNIT_STEP_DEG
    assert sum(code.startswith("RNFLTSNIT") for code in found) == 360 // TSNIT_STEP_DEG
    assert all(len(code) <= 16 for code in found)


def test_disc_group_carries_the_numeric_quality():
    found = _codes(_disc_sr())
    assert found["111029"] == pytest.approx(0.95)


def test_sr_without_profile_has_no_detail_codes():
    found = _codes(_disc_sr())
    assert not any(code.startswith(("RNFLCLK", "RNFLTSNIT", "RNFLHEM")) for code in found)
