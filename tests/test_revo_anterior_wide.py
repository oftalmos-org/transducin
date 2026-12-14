"""Revo: el «Wide Field» de córnea (3.724 µm/px, 8 mm) se clasifica como segmento anterior."""

from transducin.opt_extractor import is_anterior_volume, is_anterior_wide


def test_anterior_wide_from_axial_resolution_and_width():
    assert is_anterior_wide({"axial_um": 3.724, "scan_width_mm": 8.0})


def test_retinal_wide_field_is_not_anterior():
    assert not is_anterior_wide({"axial_um": 2.8, "scan_width_mm": 12.0})


def test_missing_params_are_not_anterior():
    assert not is_anterior_wide({})


# ── Topografía / segmento anterior de pocas posiciones (hallazgo 10-dic-2026) ──


def test_short_volume_with_anterior_axial_resolution_is_anterior():
    assert is_anterior_volume({"axial_um": 3.724, "scan_width_mm": 8.0, "n_bscans": 28, "n_ascans": 1024})


def test_retinal_volumes_are_not_anterior():
    # cubos de retina del Revo: 2.6–2.8 µm/px, sea cual sea el número de cortes
    assert not is_anterior_volume({"axial_um": 2.8, "n_bscans": 28})
    assert not is_anterior_volume({"axial_um": 2.6, "n_bscans": 168})


def test_dense_cube_is_not_anterior_even_with_coarse_axial():
    assert not is_anterior_volume({"axial_um": 3.724, "n_bscans": 256})


def test_unknown_axial_is_not_anterior():
    assert not is_anterior_volume({"n_bscans": 28})


def test_real_topography_params_from_revo_2026_12_10():
    # Parámetros leídos de las 3 topografías reales del 10-dic-2026 (sin datos del paciente)
    assert is_anterior_volume({"axial_um": 3.724, "scan_width_mm": 8.0, "n_bscans": 28, "n_ascans": 1024})
    # Cubos de retina reales de ese día y del 21-abr: 2.8 y 2.444 µm/px
    assert not is_anterior_volume({"axial_um": 2.444, "scan_width_mm": 8.0, "n_bscans": 85, "n_ascans": 640})


# ── Nombres de archivo con sello de hora de copia al final ──
from transducin.opt_extractor import _parse_revo_filename


def test_copy_stamp_without_study_time():
    g = _parse_revo_filename("PEREZ_JUAN_20261210_OD_OPTIC_NERVE_20261211_101427.opt")
    assert g and g["type"] == "OPTIC_NERVE" and g["lat"] == "R" and g["date"] == "20261210"


def test_copy_stamp_with_study_time():
    g = _parse_revo_filename("PEREZ_JUAN_20261210_101010_OS_MACULAR_20261211_101427.opt")
    assert g and g["type"] == "MACULAR" and g["lat"] == "L" and g["time"] == "101010"


def test_noel_copy_stamp():
    g = _parse_revo_filename("ABCD19900101_PEREZ_JUAN_20261210_101010_OPTIC_NERVE_OD_20261211_101427.opt")
    assert g and g["type"] == "OPTIC_NERVE" and g["noel"] == "ABCD19900101"


def test_unparseable_still_none():
    assert _parse_revo_filename("foto_suelta.opt") is None


def test_anterior_wide_16mm_is_anterior_not_ultra_wide():
    # «anterior wide» real del Revo: 6 posiciones × 8192 A-scans, 16 mm, 3.724 µm/px
    assert is_anterior_volume({"axial_um": 3.724, "scan_width_mm": 16.0, "n_bscans": 6, "n_ascans": 8192})
    # línea de retina larga: 1×10240 a 14 mm y 2.8 µm/px sigue siendo retina
    assert not is_anterior_volume({"axial_um": 2.8, "scan_width_mm": 14.0, "n_bscans": 1, "n_ascans": 10240})
