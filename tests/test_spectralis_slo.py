"""Imagen de frente (SLO/IR) de Spectralis con su identificador de adquisición, con .e2e SINTÉTICO (sin PHI)."""

from __future__ import annotations

import numpy as np
import pydicom

from tests._synthetic import build_e2e
from transducin.adapters.spectralis import SpectralisE2EAdapter
from transducin.clinical_data import OCTClinicalData
from transducin.layer_contours import TAG_ACQUISITION


def _cd() -> OCTClinicalData:
    return OCTClinicalData(
        noel_id="JAHJ19870831",
        vendor="heidelberg_spectralis",
        laterality="R",
        study_type="macular",
        study_date="20261111",
        study_time="101500",
    )


def _e2e(tmp_path, fundus):
    raw = np.random.default_rng(5).integers(0, 65536, size=(3, 8, 16), dtype=np.uint32).astype(np.uint16)
    return build_e2e(tmp_path / "APELLIDO_secreto.e2e", n_b=3, image_raw=raw, scan_mm=6.0, fundus=fundus)


def _read(files):
    by_mod = {}
    for f in files:
        ds = pydicom.dcmread(f)
        by_mod.setdefault(str(ds.Modality), []).append(ds)
    return by_mod


def test_slo_comes_with_the_oct_and_shares_its_acquisition_id(tmp_path):
    fundus = (np.arange(32 * 32) % 251).astype(np.uint8).reshape(32, 32)
    files = SpectralisE2EAdapter().to_dicom(_e2e(tmp_path, fundus), _cd(), tmp_path / "o")
    by_mod = _read(files)
    (oct_ds,), (slo,) = by_mod["OPT"], by_mod["OP"]
    assert TAG_ACQUISITION in oct_ds and TAG_ACQUISITION in slo
    assert oct_ds[TAG_ACQUISITION].value == slo[TAG_ACQUISITION].value
    assert slo.StudyInstanceUID == oct_ds.StudyInstanceUID
    assert slo.PatientID == oct_ds.PatientID and slo.Laterality == "R"
    assert np.array_equal(slo.pixel_array, fundus)


def test_slo_names_spectralis_and_invents_no_geometry(tmp_path):
    fundus = np.full((16, 16), 90, dtype=np.uint8)
    files = SpectralisE2EAdapter().to_dicom(_e2e(tmp_path, fundus), _cd(), tmp_path / "o")
    (slo,) = _read(files)["OP"]
    assert slo.Manufacturer == "Heidelberg Engineering" and slo.ManufacturerModelName == "Spectralis"
    assert "Spectralis" in slo.SeriesDescription
    blob = slo.to_json()
    assert "Revo" not in blob and "Optopol" not in blob
    assert "secreto" not in blob and "APELLIDO" not in blob
    assert "PixelSpacing" not in slo


def test_no_fundus_means_no_slo_but_oct_still_tagged(tmp_path):
    files = SpectralisE2EAdapter().to_dicom(_e2e(tmp_path, None), _cd(), tmp_path / "o")
    by_mod = _read(files)
    assert "OP" not in by_mod
    assert TAG_ACQUISITION in by_mod["OPT"][0]


def test_disc_sr_references_the_optic_nerve_volume(tmp_path):
    from pydicom.dataset import Dataset

    from transducin.sr_reference import pick_reference

    paths = []
    for name, proto, frames in (("mac", "macular", 61), ("onh", "optic_nerve", 27)):
        ds = Dataset()
        ds.Modality, ds.Laterality, ds.ProtocolName, ds.NumberOfFrames, ds.SOPInstanceUID = (
            "OPT",
            "R",
            proto,
            frames,
            name,
        )
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.77.1.5.4"
        ds.file_meta = pydicom.dataset.FileMetaDataset()
        ds.file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
        ds.file_meta.MediaStorageSOPInstanceUID = "1.2.3." + str(frames)
        ds.file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian
        p = tmp_path / f"{name}.dcm"
        ds.save_as(str(p), enforce_file_format=True)
        paths.append(p)
    assert pick_reference(paths, "R", "rnfl_circle").SOPInstanceUID == "onh"
    assert pick_reference(paths, "R", "macular").SOPInstanceUID == "mac"
