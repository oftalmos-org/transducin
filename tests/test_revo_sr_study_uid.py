"""El SR del Revo va al estudio de su propio examen, no al «primer estudio del día»."""

from __future__ import annotations

from types import SimpleNamespace

from tests import generate_synthetic_opt as g
from transducin import orthanc_client, revo_watcher

CD = SimpleNamespace(noel_id="SYNTH00000000", study_date="20260101")


def _opt(tmp_path, with_params: bool = True):
    parts = [g.build_octparams(), g.build_myopi()]
    if with_params:
        parts.insert(0, g.build_params())
    p = tmp_path / "x.opt"
    p.write_bytes(b"".join(parts))
    return p


def _no_lookup(monkeypatch):
    def boom(**_kw):
        raise AssertionError("no debe buscar en Orthanc")

    monkeypatch.setattr(revo_watcher, "resolve_study_uid", boom)


def test_uses_image_study_uid_first(tmp_path, monkeypatch):
    _no_lookup(monkeypatch)
    ref = SimpleNamespace(StudyInstanceUID="1.2.3.444")
    assert revo_watcher.sr_study_uid(_opt(tmp_path), CD, ref, fallback_uid="1.9") == "1.2.3.444"


def test_without_images_uses_opt_params_uid(tmp_path, monkeypatch):
    # Biometría: sin imágenes, el UID que el Revo guardó en PARAMS identifica su estudio.
    _no_lookup(monkeypatch)
    assert revo_watcher.sr_study_uid(_opt(tmp_path), CD, None, fallback_uid="1.9") == g.STUDY_UID


def test_without_params_asks_orthanc_for_a_unique_study(tmp_path, monkeypatch):
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return "1.2.3.555"

    monkeypatch.setattr(revo_watcher, "resolve_study_uid", fake)
    uid = revo_watcher.sr_study_uid(_opt(tmp_path, with_params=False), CD, None, fallback_uid="1.9")
    assert uid == "1.2.3.555"
    assert seen["unique_only"] is True
    assert seen["study_date"] == "20260101"


def test_without_params_and_no_lookup_returns_fallback(tmp_path, monkeypatch):
    _no_lookup(monkeypatch)
    assert revo_watcher.sr_study_uid(_opt(tmp_path, with_params=False), CD, None, "1.9", lookup=False) == "1.9"


def _orthanc(monkeypatch, studies: list[str]):
    monkeypatch.setattr(orthanc_client, "_post_json", lambda *a, **k: studies)
    monkeypatch.setattr(
        orthanc_client,
        "_get_json",
        lambda url, **k: {"MainDicomTags": {"StudyInstanceUID": "uid-" + url.rsplit("/", 1)[-1]}},
    )


def test_resolve_unique_only_refuses_to_pick_among_several(monkeypatch):
    _orthanc(monkeypatch, ["a", "b"])
    kw = {"noel_id": "X", "study_date": "20260101", "fallback_uid": "fb", "orthanc_base_url": "http://h"}
    assert orthanc_client.resolve_study_uid(**kw, unique_only=True) == "fb"
    # Comportamiento por defecto sin cambios para los demás watchers.
    assert orthanc_client.resolve_study_uid(**kw) == "uid-a"


def test_resolve_unique_only_accepts_a_single_study(monkeypatch):
    _orthanc(monkeypatch, ["a"])
    kw = {"noel_id": "X", "study_date": "20260101", "fallback_uid": "fb", "orthanc_base_url": "http://h"}
    assert orthanc_client.resolve_study_uid(**kw, unique_only=True) == "uid-a"
