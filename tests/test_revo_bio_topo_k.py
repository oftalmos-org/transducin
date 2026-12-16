# SPDX-License-Identifier: Apache-2.0
"""K de la biometría desde la topografía del mismo ojo y día (datos sintéticos, sin archivos reales)."""

import math
from pathlib import Path

import numpy as np

from transducin import revo_anterior as ra
from transducin import sr_builder
from transducin.clinical_data import OCTClinicalData
from transducin.opt_extractor import find_topography_for_biometry
from transducin.sr_builder import build_sr

N_A, LATERAL, AXIAL = 1024, 8000 / 1024, 3.724


def _image_rows(k_by_meridian):
    """Meridianos de una córnea tórica en coordenadas reales, pasados a la imagen (escala lateral por profundidad)."""
    scale = AXIAL / 1000.0 / ra.KERATO_AXIAL_INDEX
    xt = np.linspace(-3.0, 3.0, 4000)
    u = (np.arange(N_A) - (N_A - 1) / 2) * LATERAL / 1000.0
    rows = []
    for k in k_by_meridian:
        r = 337.5 / k
        zt = ra.KERATO_SCALE_Z0_MM + r - np.sqrt(r**2 - xt**2)
        xi = xt / (1 + (zt - ra.KERATO_SCALE_Z0_MM) / ra.KERATO_SCALE_L_MM)  # x en la imagen
        rows.append(np.interp(u, xi, zt) / scale)
    rows += [np.full(N_A, 100.0)] * ra.TOPO_EXTRA_ROWS
    return np.array(rows)


def _toric(n, kf, ks, flat_axis):
    # meridiano k a 180°·k/N recorrido en sentido horario: ángulo TABO = (180 − 180·k/N) mod 180
    tabo = [(180 - 180 * k / n) % 180 for k in range(n)]
    km, amp = (kf + ks) / 2, (ks - kf) / 2
    return [km - amp * math.cos(2 * math.radians(t - flat_axis)) for t in tabo]


def test_keratometry_recovers_kf_ks_and_axis():
    for n, kf, ks, axis in ((26, 43.0, 47.0, 170.0), (16, 41.5, 44.0, 20.0)):
        res = ra.compute_keratometry(_image_rows(_toric(n, kf, ks, axis)), AXIAL, LATERAL)
        assert res.n_meridians == n
        assert math.isclose(res.kf_d, kf, abs_tol=0.05) and math.isclose(res.ks_d, ks, abs_tol=0.05)
        assert math.isclose(res.km_d, (kf + ks) / 2, abs_tol=0.05)
        d = abs(res.flat_axis_deg - axis) % 180
        assert min(d, 180 - d) < 1.0


def test_keratometry_needs_16_meridians():
    assert ra.compute_keratometry(_image_rows([43.0] * 15)[:16], AXIAL, LATERAL) is None


def _bio(**extra):
    return OCTClinicalData(
        noel_id="ABCD19800101", laterality="R", study_type="biometry", study_date="20260226", **extra
    )


def _codes(sr):
    found = {}

    def walk(seq):
        for it in seq:
            if "ConceptNameCodeSequence" in it and "MeasuredValueSequence" in it:
                mv = it.MeasuredValueSequence[0]
                found[it.ConceptNameCodeSequence[0].CodeValue] = (
                    float(mv.NumericValue),
                    mv.MeasurementUnitsCodeSequence[0].CodeValue,
                )
            if "ContentSequence" in it:
                walk(it.ContentSequence)

    walk(sr.ContentSequence)
    return found


def _topo_k(**extra):
    return _bio(
        axial_length_mm=24.0,
        bio_topo_km_d=45.2,
        bio_topo_kf_d=43.4,
        bio_topo_ks_d=47.0,
        bio_topo_axis_deg=178.0,
        bio_topo_source="20260226_154249",
        bio_topo_days=0,
        **extra,
    )


def _tracking_uids(sr):
    out = []

    def walk(seq):
        for it in seq:
            if getattr(it, "ValueType", "") == "TEXT" and "TextValue" in it:
                out.append(str(it.TextValue))
            if "ContentSequence" in it:
                walk(it.ContentSequence)

    walk(sr.ContentSequence)
    return out


def test_biometry_sr_gets_km_axis_and_source_but_not_kf_ks_by_default(monkeypatch):
    monkeypatch.setattr(sr_builder, "_BIO_TOPO_KFKS", False)
    sr = build_sr(_topo_k())
    found = _codes(sr)
    assert found["TOPOKM"] == (45.2, "[diop]")
    assert found["KFLATAXIS"] == (178.0, "deg")
    assert found["KTOPODAYS"] == (0.0, "d")
    assert "699664006" not in found and "699662005" not in found
    assert any(t.endswith("-Ktopo-20260226_154249") for t in _tracking_uids(sr))


def test_kf_ks_from_topography_only_with_switch(monkeypatch):
    monkeypatch.setattr(sr_builder, "_BIO_TOPO_KFKS", True)
    found = _codes(build_sr(_topo_k()))
    assert found["699664006"] == (43.4, "[diop]") and found["699662005"] == (47.0, "[diop]")
    # Si el MYOPI sí trae K, mandan las suyas
    found = _codes(build_sr(_topo_k(k1_mm=7.8, k2_mm=7.6)))
    assert math.isclose(found["699664006"][0], 337.5 / 7.8, abs_tol=1e-3)


def test_find_topography_same_patient_eye_day_nearest(tmp_path):
    name = "PEREZ GOMEZ_ANA MARIA"
    bio = tmp_path / f"{name}_20260226_154839_OD_BMETR.opt"
    bio.write_bytes(b"MYOPI")
    (tmp_path / f"{name}_20260226_154249_OD_OCT.opt").write_bytes(b"..TOPOCOREL..")  # la buena
    (tmp_path / f"{name}_20260226_120000_OD_OCT.opt").write_bytes(b"..TOPOCOREL..")  # más lejos en hora
    (tmp_path / f"{name}_20260226_154800_OD_OCT.opt").write_bytes(b"macula")  # más cerca, pero no es topografía
    (tmp_path / f"{name}_20260226_154401_OS_OCT.opt").write_bytes(b"..TOPOCOREL..")  # otro ojo
    (tmp_path / "OTRO PACIENTE_X_20260226_154840_OD_OCT.opt").write_bytes(b"..TOPOCOREL..")  # otro paciente
    (tmp_path / f"{name}_20260227_154839_OD_OCT.opt").write_bytes(b"..TOPOCOREL..")  # otro día
    cd = OCTClinicalData(laterality="R", study_date="20260226", study_time="154839", study_type="biometry")
    path, stamp = find_topography_for_biometry(bio, cd)
    assert path.name.endswith("_20260226_154249_OD_OCT.opt") and stamp == "20260226_154249"


def test_find_topography_in_processed(tmp_path):
    bio = tmp_path / "PEREZ GOMEZ_ANA MARIA_20260226_154839_OD_BMETR.opt"
    bio.write_bytes(b"MYOPI")
    (tmp_path / "processed").mkdir()
    (tmp_path / "processed" / "ABCD19800101_20260226_OD_ANTERIOR.opt").write_bytes(b"..TOPOCOREL..")
    cd = OCTClinicalData(
        noel_id="ABCD19800101", laterality="R", study_date="20260226", study_time="154839", study_type="biometry"
    )
    assert find_topography_for_biometry(bio, cd)[1] == "20260226"
    cd.noel_id = "WXYZ19900101"
    assert find_topography_for_biometry(bio, cd) is None


# ── Calidad, medidas rotas y búsqueda en la base nativa del Revo ───────────────
def _has_quality_flag(sr):
    def walk(seq):
        for it in seq:
            if "ConceptCodeSequence" in it and it.ConceptCodeSequence[0].CodeValue == "111069":
                return True
            if "ContentSequence" in it and walk(it.ContentSequence):
                return True
        return False

    return walk(sr.ContentSequence)


def test_k_group_flagged_when_tqf_not_ok():
    assert not _has_quality_flag(build_sr(_topo_k(bio_topo_tqf=1)))
    assert _has_quality_flag(build_sr(_topo_k(bio_topo_tqf=2)))
    assert _has_quality_flag(build_sr(_topo_k(bio_topo_tqf=None)))


def _fake_topo(monkeypatch, kf, ks, tqf=1):
    import datetime as dt

    from transducin import opt_extractor, revo_native, revo_opt_reader

    exam = revo_native.NativeExam(Path("x"), dt.datetime(2026, 2, 26, 15, 42, 49))
    monkeypatch.setattr(exam.__class__, "read_blob", lambda self: b"")
    monkeypatch.setattr(revo_native, "find_topography_for_biometry", lambda *a, **k: exam)
    monkeypatch.setattr(revo_opt_reader, "parse_opt_chunks", lambda raw: {"TOPOCOREL": {}})
    monkeypatch.setattr(revo_opt_reader, "parse_octparams", lambda raw, ch: {"axial_um": AXIAL, "lateral_um": LATERAL})
    monkeypatch.setattr(revo_opt_reader, "extract_layer", lambda raw, ch, name: np.zeros((18, 8)))
    monkeypatch.setattr(
        ra, "compute_keratometry", lambda top, a, b: ra.KeratometryResult(kf, ks, (kf + ks) / 2, 10.0, 16)
    )
    monkeypatch.setattr(ra, "topography_tqf", lambda raw, ch: tqf)
    return opt_extractor


def test_native_topography_fills_k(monkeypatch):
    oe = _fake_topo(monkeypatch, 43.0, 44.5, tqf=2)
    cd = _bio(study_time="154839")
    oe._apply_topography_keratometry(cd, Path("bio.opt"))
    assert cd.bio_topo_source == "20260226_154249" and cd.bio_topo_tqf == 2
    assert math.isclose(cd.bio_topo_km_d, 43.75)


def test_broken_topography_cylinder_gives_no_k(monkeypatch):
    oe = _fake_topo(monkeypatch, 40.0, 59.0)
    cd = _bio(study_time="154839")
    oe._apply_topography_keratometry(cd, Path("bio.opt"))
    assert cd.bio_topo_km_d is None and not cd.bio_topo_source


def _soct_db(tmp_path):
    import datetime as dt
    import sqlite3

    db = tmp_path / "SOCT.db"
    con = sqlite3.connect(db)
    con.execute("create table storages (id integer, location text, current integer)")
    con.execute(
        "create table exams (id integer, patient integer, datetime integer, eye integer, kind integer,"
        " param1 integer, param2 integer, storage integer, path text)"
    )
    con.execute("insert into storages values (1, ?, 1)", (str(tmp_path) + "\\",))

    def ms(h, m, s, day=26):
        return int(dt.datetime(2026, 2, day, h, m, s).timestamp() * 1000)

    rows = [
        (1, 7, ms(15, 48, 39), 2, 4, 2, 0, "bio"),  # biometría OD
        (2, 7, ms(15, 42, 49), 2, 1, 4, 7, "t1"),  # topografía OD del mismo día (la buena)
        (3, 7, ms(9, 0, 0), 2, 1, 4, 7, "t2"),  # otra topografía OD, más lejos en hora
        (4, 7, ms(15, 44, 1), 1, 1, 4, 7, "t3"),  # OS
        (5, 8, ms(15, 49, 0), 2, 1, 4, 7, "t4"),  # otro paciente
        (6, 7, ms(15, 48, 0, day=27), 2, 1, 4, 7, "t5"),  # otro día
    ]
    for r in rows:
        con.execute("insert into exams values (?, ?, ?, ?, ?, ?, ?, 1, ?)", r)
        (tmp_path / r[-1]).mkdir()
        (tmp_path / r[-1] / "analysis.dat").write_bytes(b"x")
    con.commit()
    con.close()
    return db


def test_native_lookup_same_patient_eye_day(tmp_path):
    from transducin import revo_native

    db = _soct_db(tmp_path)
    ex = revo_native.find_topography_for_biometry("20260226", "154839", "R", db=db)
    assert ex.folder.name == "t1" and ex.stamp == "20260226_154249"
    assert revo_native.find_topography_for_biometry("20260226", "154839", "L", db=db) is None  # sin biometría OS
    assert revo_native.find_topography_for_biometry("20260226", "120000", "R", db=db) is None  # otra hora
    assert revo_native.find_topography_for_biometry("20260226", "154839", "R", db=tmp_path / "no.db") is None
