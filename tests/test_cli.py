"""``transducin convert``: local conversion without a NOEL ID, network or changes to the source."""

import hashlib
import shutil
import socket
from pathlib import Path

import numpy as np
import pydicom
import pytest

from tests._synthetic import build_e2e, build_fda
from transducin.cli import main

OPT = Path(__file__).parent / "fixtures" / "synthetic_macular.opt"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("convert opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(folder: Path) -> list[pydicom.Dataset]:
    return [pydicom.dcmread(p) for p in sorted(folder.rglob("*.dcm"))]


def test_opt_without_noel_id_gives_image_and_report_and_keeps_source(tmp_path):
    source = tmp_path / "in" / "scan macular OD.opt"
    source.parent.mkdir()
    shutil.copy(OPT, source)
    before = _digest(source)

    assert main(["convert", str(source.parent), "-o", str(tmp_path / "out")]) == 0

    assert _digest(source) == before
    assert list(source.parent.iterdir()) == [source]
    datasets = _read(tmp_path / "out")
    assert {ds.Modality for ds in datasets} == {"OPT", "SR"}
    assert len({ds.StudyInstanceUID for ds in datasets}) == 1
    assert len({ds.StudyDate for ds in datasets}) == 1
    assert all(not ds.PatientID for ds in datasets)


def test_patient_id_replaces_the_one_in_the_file_name(tmp_path):
    source = tmp_path / "SILT19900101_20260101_OD_MACULAR.opt"
    shutil.copy(OPT, source)

    assert main(["convert", str(source), "-o", str(tmp_path / "out"), "--patient-id", "STUDY-01"]) == 0

    datasets = _read(tmp_path / "out")
    assert datasets
    for ds in datasets:
        assert ds.PatientID == "STUDY-01"
        assert not ds.PatientBirthDate
        assert "SILT" not in str(ds.PatientName)


def test_second_run_does_not_overwrite(tmp_path):
    source = tmp_path / "scan.opt"
    shutil.copy(OPT, source)
    for _ in range(2):
        assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["scan", "scan_2"]


def test_e2e_writes_image_and_report(tmp_path):
    raw = np.full((25, 64, 256), 0x7000, dtype=np.uint16)
    source = build_e2e(tmp_path / "a.e2e", image_raw=raw, patient_id="DEVICE-7")
    assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 0
    datasets = _read(tmp_path / "out")
    assert {ds.Modality for ds in datasets} == {"OPT", "SR"}
    assert {ds.PatientID for ds in datasets} == {"DEVICE-7"}


def test_fda_writes_report_only(tmp_path):
    source = build_fda(tmp_path / "a.fda")
    assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 0
    assert {ds.Modality for ds in _read(tmp_path / "out")} == {"SR"}


def test_fda_with_unknown_layer_names_says_why(tmp_path, capsys):
    names = {f"MULTILAYERS_{n}": f"RETINA_{k}" for k, n in enumerate((1, 2, 4, 7), 1)}
    source = build_fda(tmp_path / "a.fda", layer_ids=names)
    assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 1
    assert "nothing was measured" in capsys.readouterr().err


def test_bad_files_fail_with_a_message_and_leave_no_folder(tmp_path, capsys):
    broken = tmp_path / "broken.opt"
    broken.write_bytes(b"not an export")
    assert main(["convert", str(broken), str(tmp_path / "missing.opt"), "-o", str(tmp_path / "out")]) == 1
    err = capsys.readouterr().err
    assert "missing.opt: not found" in err
    assert not list((tmp_path / "out").glob("*"))


def test_cirrus_files_are_reported_as_skipped(tmp_path, capsys):
    (tmp_path / "x.dcm").write_bytes(b"")
    assert main(["convert", str(tmp_path), "-o", str(tmp_path / "out")]) == 1
    assert "transducin watch" in capsys.readouterr().err


def test_version_matches_package(capsys):
    from transducin import __version__

    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out
