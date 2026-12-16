"""PTS 925Wi watcher: PDF desde Orthanc, sin SR vacíos y sin duplicados cuando Orthanc tarda."""

from __future__ import annotations

from pydicom.dataset import Dataset

from transducin import pts925_extractor, pts925_watcher
from transducin.clinical_data import VisualFieldData


def _pdf_ds() -> Dataset:
    ds = Dataset()
    ds.Manufacturer = "Optopol Technology"
    ds.ManufacturerModelName = "PTS 925W"
    ds.Modality = "OPV"
    ds.SOPInstanceUID = "1.2.3"
    ds.PatientID = "ABCD19800101"
    ds.StudyDate = "20260311"
    ds.Laterality = "L"
    ds.MIMETypeOfEncapsulatedDocument = "application/pdf"
    ds.EncapsulatedDocument = b"%PDF-1.4 falso"
    return ds


def test_dataset_with_pdf_uses_the_pdf_parser(monkeypatch):
    seen = {}

    def fake_parse(pdf_bytes, source_file=""):
        seen["bytes"] = pdf_bytes
        return VisualFieldData(noel_id="", laterality="", study_date="", md_db=-1.2, psd_db=2.3)

    monkeypatch.setattr(pts925_extractor, "_parse_vf_pdf", fake_parse)
    vf = pts925_watcher.extract_from_dicom(_pdf_ds())
    assert seen["bytes"].startswith(b"%PDF")
    assert vf.md_db == -1.2 and vf.psd_db == 2.3
    # Lateralidad, NOEL y fecha se completan desde los tags DICOM.
    assert vf.laterality == "L" and vf.noel_id == "ABCD19800101" and vf.study_date == "20260311"


def test_dataset_without_any_value_gives_no_sr():
    ds = Dataset()  # p. ej. el Secondary Capture (imagen) que acompaña al PDF
    ds.SOPInstanceUID = "1.2.4"
    ds.PatientID = "ABCD19800101"
    ds.Laterality = "R"
    assert pts925_watcher.extract_from_dicom(ds) is None


def test_orthanc_timeout_means_unknown_not_unpaired(monkeypatch):
    monkeypatch.setattr(pts925_watcher, "_get_json", lambda url, timeout=10: None)
    assert pts925_watcher._study_has_transducin_sr("abc") is None

    series = [{"ID": "s1", "ParentStudy": "st1", "Instances": ["i1"]}]
    monkeypatch.setattr(pts925_watcher, "_post_json", lambda url, payload, timeout=10: series)
    monkeypatch.setattr(
        pts925_watcher,
        "_get_json",
        lambda url, timeout=10: (
            {"MainDicomTags": {"StudyInstanceUID": "1.2", "PatientID": "X", "StudyDate": "2026"}}
            if url.endswith("/studies/st1")
            else None
        ),
    )
    monkeypatch.setattr(pts925_watcher, "_study_has_transducin_sr", lambda oid: None)
    assert pts925_watcher.find_unpaired_opv_series() == []


def test_failed_upload_does_not_try_the_next_instance(monkeypatch):
    calls = {"upload": 0}
    monkeypatch.setattr(pts925_watcher, "_get_bytes", lambda url, timeout=30: b"x")
    monkeypatch.setattr(pts925_watcher.pydicom, "dcmread", lambda f: Dataset())
    monkeypatch.setattr(
        pts925_watcher,
        "extract_from_dicom",
        lambda ds: VisualFieldData(noel_id="ABCD19800101", laterality="L", study_date="2026", md_db=-1.0),
    )

    class _SR(Dataset):
        def save_as(self, buf, **kw):
            buf.write(b"sr")

    monkeypatch.setattr(pts925_watcher, "build_vf_sr", lambda *a, **k: _SR())

    def fail(_b):
        calls["upload"] += 1

    monkeypatch.setattr(pts925_watcher, "_upload_dicom", fail)
    entry = {"patient_id": "X", "study_date": "2026", "study_uid": "1.2.3", "instances": ["a", "b"]}
    assert pts925_watcher.process_unpaired_opv(entry) is False
    assert calls["upload"] == 1
