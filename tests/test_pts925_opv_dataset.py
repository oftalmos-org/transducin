"""El watcher del PTS 925Wi extrae un OPV estructurado desde un Dataset en memoria."""

from __future__ import annotations

from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

from transducin import pts925_watcher
from transducin.dicom_config import SOP_PERIMETRY


def _code(meaning: str) -> Dataset:
    c = Dataset()
    c.CodeValue, c.CodingSchemeDesignator, c.CodeMeaning = "X", "99TEST", meaning
    return c


def _global(meaning: str, value: float) -> Dataset:
    it = Dataset()
    it.ConceptNameCodeSequence = Sequence([_code(meaning)])
    m = Dataset()
    m.NumericValue = value
    it.MeasuredValueSequence = Sequence([m])
    return it


def _point(x: float, y: float, sens: float) -> Dataset:
    p = Dataset()
    p.add_new((0x0024, 0x0090), "FL", x)
    p.add_new((0x0024, 0x0091), "FL", y)
    p.add_new((0x0024, 0x0094), "FL", sens)
    return p


def _opv(with_indices: bool = True) -> Dataset:
    ds = Dataset()
    ds.SOPClassUID = str(SOP_PERIMETRY)
    ds.SOPInstanceUID = "1.2.3.4.5"
    ds.PatientID = "ABCD19800101"
    ds.PatientName = "TEST^OPV"
    ds.StudyDate = "20260311"
    ds.Laterality = "L"
    ds.SeriesDescription = "Threshold 24-2 SITA Standard"
    ds.add_new((0x0024, 0x0042), "FL", 3.0)  # falsos positivos %
    ds.add_new((0x0024, 0x0046), "FL", 5.0)  # falsos negativos %
    ds.add_new((0x0024, 0x0050), "US", 20)  # controles de fijación
    ds.add_new((0x0024, 0x0051), "US", 2)  # pérdidas de fijación
    if with_indices:
        ds.add_new(
            (0x0024, 0x0067),
            "SQ",
            Sequence([_global("Mean Deviation", -2.5), _global("Pattern Standard Deviation", 1.8)]),
        )
    ds.add_new((0x0024, 0x0089), "SQ", Sequence([_point(3, 3, 30), _point(-3, 3, 28)]))
    return ds


def test_extract_from_dataset_reads_structured_opv():
    vf = pts925_watcher._extract_from_dataset(_opv())
    assert vf is not None
    assert vf.noel_id == "ABCD19800101"
    assert vf.laterality == "L"
    assert vf.study_date == "20260311"
    assert vf.md_db == -2.5 and vf.psd_db == 1.8
    assert vf.fixation_losses == 0.1
    assert vf.false_pos_pct == 3.0 and vf.false_neg_pct == 5.0
    assert vf.test_pattern == "24-2" and vf.strategy == "SITA Standard"
    assert len(vf.points) == 2 and vf.points[0].threshold_db == 30


def test_extract_from_dataset_without_global_indices_does_not_fail():
    vf = pts925_watcher._extract_from_dataset(_opv(with_indices=False))
    assert vf is not None
    assert vf.md_db is None and vf.psd_db is None
    assert len(vf.points) == 2
