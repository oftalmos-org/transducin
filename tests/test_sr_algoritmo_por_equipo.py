"""El parámetro de algoritmo del SR nombra el equipo de origen, no siempre el Revo."""

import pytest

from transducin.sr_builder import _algo_id


@pytest.mark.parametrize(
    ("vendor", "esperado"),
    [
        ("optopol_revo", "Revo FC130"),
        ("heidelberg_spectralis", "Spectralis"),
        ("topcon_dri_oct", "Topcon"),
        ("zeiss_cirrus", "Cirrus"),
        ("unknown", "unknown"),
    ],
)
def test_algoritmo_nombra_su_equipo(vendor, esperado):
    params = " ".join(str(item.TextValue) for item in _algo_id(vendor))
    assert esperado in params
    if vendor != "optopol_revo":
        assert "Revo" not in params
