# SPDX-License-Identifier: Apache-2.0
"""Disco del Revo: volumen del borde, mínimo borde/disco, DDLS, copa V/H y QI; y hora real de cada toma. Sintético."""

import datetime as dt
import math
import sqlite3

import numpy as np
import pytest

from transducin.clinical_data import OCTClinicalData
from transducin.opt_extractor import estimate_qi
from transducin.revo_native import find_exam_time
from transducin.revo_opt_reader import build_dicom_enface, ddls_stage, disc_metrics_from_markers
from transducin.sr_builder import build_sr

N_B, N_A = 64, 200
PARAMS = {"axial_um": 3.0, "lateral_um": 10.0, "scan_width_mm": 0.64, "depth_px": 1024}  # celdas de 10 × 10 µm


def _round_disc(disc_r, cup_r, shift=0):
    """Disco y copa circulares (radios en celdas); la copa se corre ``shift`` celdas a la derecha."""
    top = np.full((N_B, N_A), 200.0, dtype=np.float32)
    markers = np.full((N_B, 4), np.nan)
    for b in range(N_B):
        y = b - 32
        if abs(y) < disc_r:
            w = math.sqrt(disc_r**2 - y**2)
            markers[b] = [100 - w, 300.0, 100 + w, 300.0]
        x = np.arange(N_A) - 100 - shift
        top[b, x**2 + y**2 < cup_r**2] = 320.0
    return disc_metrics_from_markers(top, markers, PARAMS)


def test_rim_volume_is_measured_from_the_shifted_plane():
    m = _round_disc(30, 12)
    # borde a (250 − 200) px × 3 µm = 0.15 mm sobre el plano desplazado
    assert math.isclose(m["rim_vol_mm3"], 0.15 * math.pi * (0.30**2 - 0.12**2), rel_tol=0.04)
    assert math.isclose(m["cup_vh_ratio"], 1.0, abs_tol=0.05)


def test_minimum_rim_to_disc_follows_the_thinnest_side():
    assert math.isclose(_round_disc(30, 12)["rim_disc_min"], 18 / 60, abs_tol=0.03)
    assert math.isclose(_round_disc(30, 12, shift=10)["rim_disc_min"], 8 / 60, abs_tol=0.03)


def test_cup_reaching_the_margin_counts_as_absent_rim():
    m = _round_disc(30, 12, shift=19)
    assert m["rim_disc_min"] < 0.03
    assert m["ddls"] >= 6


@pytest.mark.parametrize(
    ("rim", "absent", "diameter", "stage"),
    [(0.45, 0, 1.7, 1), (0.30, 0, 1.7, 2), (0.17, 0, 1.5, 4), (0.13, 0, 1.56, 4), (0.05, 0, 1.7, 5), (0.0, 30, 1.7, 6),
     (0.0, 100, 1.7, 8), (0.0, 300, 1.7, 10), (0.17, 0, 1.4, 5), (0.17, 0, 2.2, 3), (0.0, 300, 1.4, 10)],
)  # fmt: skip
def test_ddls_stage(rim, absent, diameter, stage):
    assert ddls_stage(rim, absent, diameter) == stage


@pytest.mark.parametrize(("sqi", "qi"), [(0.884, 10), (0.880, 10), (0.85, 10), (0.81, 9), (1.0, 10), (0.0, 0)])
def test_qi_known_eyes(sqi, qi):
    assert estimate_qi(sqi) == qi


def test_ng_exams_stay_below_the_quality_cut():
    assert max(estimate_qi(0.36), estimate_qi(0.27)) < 4


def test_sr_carries_the_new_disc_measures():
    cd = OCTClinicalData(
        noel_id="XXXX20000101", laterality="R", study_type="optic_nerve", study_date="20260101", study_time="112506",
        acquisition_time="112619", cup_disc_ratio=0.14, rim_vol_mm3=0.33, rim_disc_min=0.17, ddls=4, cup_vh_ratio=0.77,
        cup_method="dmarkers_plane", sqi_mean=0.88, qi=10,
    )  # fmt: skip
    sr = build_sr(cd)
    found = {}

    def walk(seq):
        for it in seq:
            if "MeasuredValueSequence" in it:
                found[it.ConceptNameCodeSequence[0].CodeValue] = float(it.MeasuredValueSequence[0].NumericValue)
            walk(it.get("ContentSequence", []))

    walk(sr.ContentSequence)
    for code, value in {
        "RIMVOL": 0.33,
        "RIMDISCMIN": 0.17,
        "DDLS": 4,
        "CUPVHRATIO": 0.77,
        "QI": 10,
        "111029": 0.88,
    }.items():
        assert math.isclose(found[code], value, abs_tol=1e-4), code
    assert (sr.SeriesDate, sr.SeriesTime) == ("20260101", "112619")


def _db(tmp_path, rows):
    db = tmp_path / "SOCT.db"
    con = sqlite3.connect(db)
    con.execute("create table exams (guid text, datetime integer)")
    con.executemany("insert into exams values (?, ?)", rows)
    con.commit()
    con.close()
    return db


def test_exam_time_comes_from_the_guid_in_params(tmp_path):
    when = [dt.datetime(2026, 7, 7, 11, 26, s) for s in (6, 19)]
    guids = ["A1B2C3D4E5F60718293A4B5C6D7E8F9", "B1B2C3D4E5F60718293A4B5C6D7E8F9"]
    db = _db(tmp_path, [(g, int(w.timestamp() * 1000)) for g, w in zip(guids, when, strict=True)])
    assert find_exam_time(b"\x05\x00" + guids[1].encode() + b"soct", db) == when[1]
    assert find_exam_time(b"sin guid", db) is None
    assert find_exam_time(guids[0].encode(), tmp_path / "no.db") is None


def test_image_times_are_those_of_the_take():
    args = {"image": np.zeros((8, 8), np.uint8), "image_type": "FNDSRECO", "noel_id": "XXXX20000101",
            "study_date": "20260707", "study_time": "112506", "laterality": "R"}  # fmt: skip
    ds = build_dicom_enface(**args, acquisition_time="112619")
    assert ds.StudyTime == "112506"
    assert ds.SeriesTime == ds.AcquisitionTime == ds.ContentTime == "112619"
    assert build_dicom_enface(**args).SeriesTime == "112506"
