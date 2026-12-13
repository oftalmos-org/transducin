# SPDX-License-Identifier: Apache-2.0
"""ProtocolName (0018,1030) siempre lleno y con el nombre que Gass lee; SR solo con números."""

import numpy as np

from transducin.clinical_data import OCTClinicalData, RNFLSectors, normalize_study_type, protocol_name
from transducin.opt_extractor import _map_study_type
from transducin.revo_opt_reader import build_dicom_enface, build_dicom_oct


def test_topo_and_anterior_map_to_the_name_gass_reads():
    assert _map_study_type("TOPO") == "anterior"
    assert _map_study_type("ANTERIOR") == "anterior"
    assert normalize_study_type("anterior_segment") == "anterior"


def test_protocol_name_is_never_empty():
    assert protocol_name("") == "unknown"
    assert protocol_name("macular") == "macular"
    assert protocol_name("anterior_segment") == "anterior"


def _oct(study_type):
    return build_dicom_oct([np.zeros((8, 8), dtype=np.uint8)], "XXXX20000101", "20260421", "R", study_type=study_type)


def test_oct_without_type_has_protocol_name():
    ds = _oct("")
    assert ds.ProtocolName == "unknown"
    assert ds.SeriesDescription == "Revo FC130 OCT OD"


def test_oct_anterior_segment_is_written_as_anterior():
    ds = _oct("anterior_segment")
    assert ds.ProtocolName == "anterior"
    assert ds.BodyPartExamined == "EYE ANTERIOR SEGMENT"


def test_enface_without_type_has_protocol_name():
    ds = build_dicom_enface(np.zeros((8, 8), dtype=np.uint8), "XXXX20000101", "20260421", "L", image_type="SLO")
    assert ds.ProtocolName == "unknown"


def test_has_measurements_counts_every_value_the_sr_writes():
    assert not OCTClinicalData(study_type="").has_measurements()
    assert OCTClinicalData(k1_mm=7.8).has_measurements()
    assert OCTClinicalData(rim_area_mm2=1.2).has_measurements()
    assert OCTClinicalData(rnfl=RNFLSectors(global_avg=90.0)).has_measurements()
