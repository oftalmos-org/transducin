"""El nombre del archivo de origen (lleva apellidos y nombre) no entra al DICOM."""

from transducin.clinical_data import ETDRSGrid, OCTClinicalData
from transducin.source_ref import source_ref
from transducin.sr_builder import build_sr

_NOMBRE = "GHOST_SILTSPOOK_20000101_120000_OS_OCT.opt"


def test_source_ref_es_huella_sin_nombre():
    ref = source_ref(_NOMBRE)
    assert ref.startswith("sha256:") and ref.endswith(".opt")
    assert "GHOST" not in ref and "SILTSPOOK" not in ref
    assert ref == source_ref("/otra/carpeta/" + _NOMBRE)  # solo cuenta el nombre
    assert source_ref("") == ""


def test_sr_no_lleva_el_nombre_del_archivo():
    cd = OCTClinicalData(
        noel_id="GHSI20000101",
        vendor="optopol_revo",
        source_file=_NOMBRE,
        study_date="20000101",
        study_time="120000",
        laterality="L",
        study_type="macular",
        patient_name="SILTSPOOK^GHOST",
        patient_dob="20000101",
        cmt_um=245.5,
        etdrs_grid=ETDRSGrid(C=245.5, S1=310.0, N1=295.0, I1=305.0, T1=288.0),
        extraction_confidence="assumed",
    )
    sr = build_sr(cd)
    assert sr[0x0009, 0x1002].value == source_ref(_NOMBRE)
    # El nombre del paciente sí va en PatientName; fuera de ahí no debe aparecer.
    fugas = [
        el.tag for el in sr.iterall() if el.VR != "SQ" and el.keyword != "PatientName" and "SILTSPOOK" in str(el.value)
    ]
    assert fugas == []
