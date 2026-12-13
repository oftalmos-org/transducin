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
