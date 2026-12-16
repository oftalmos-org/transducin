# SPDX-License-Identifier: Apache-2.0
"""Códigos de medición del SR tras la auditoría de terminología.

Los códigos SNOMED-CT que Transducin emitía no existen o significan otra cosa. El SR nuevo usa
LOINC (rejilla ETDRS), DCM (RNFL, calidad) y SNOMED-CT reales; lo que no tiene código estándar
va en el esquema privado 99OFTALMOS. Los lectores siguen aceptando los SR ya guardados.
"""

import math

from pydicom.dataset import Dataset

from transducin import api
from transducin.clinical_data import ETDRSGrid, OCTClinicalData, RNFLSectors
from transducin.sr_builder import build_sr
from transducin.verify_sr import _find_codes_in_content

# Códigos que no existen en SNOMED-CT o apuntan a otro concepto (252416005 = Histopathology test)
RETIRED = {
    "422453003",
    "422399008",
    "422995006",
    "422455005",
    "363932005",
    "363930007",
    "252017007",
    "397545004",
    "252014009",
    "252016006",
    "255454004",
    "255352004",
    "252416005",
}


def _measurements(sr) -> dict[str, list[float]]:
    found: dict[str, list[float]] = {}

    def walk(seq):
        for item in seq:
            if "ConceptNameCodeSequence" in item and "MeasuredValueSequence" in item:
                code = item.ConceptNameCodeSequence[0].CodeValue
                found.setdefault(code, []).append(float(item.MeasuredValueSequence[0].NumericValue))
            if "ContentSequence" in item:
                walk(item.ContentSequence)

    walk(sr.ContentSequence)
    return found


def _all_code_values(ds) -> set[str]:
    """Todo CodeValue del dataset, en cualquier secuencia y profundidad."""
    values: set[str] = set()
    for elem in ds:
        if elem.VR == "SQ":
            for item in elem.value:
                values |= _all_code_values(item)
        elif elem.keyword == "CodeValue":
            values.add(str(elem.value))
    return values


def _macular(vendor="optopol_revo", **extra) -> OCTClinicalData:
    return OCTClinicalData(
        noel_id="XXXX20000101",
        vendor=vendor,
        laterality="R",
        study_type="macular",
        study_date="20260101",
        **extra,
    )


def _optic_nerve() -> OCTClinicalData:
    return OCTClinicalData(
        noel_id="XXXX20000101",
        laterality="L",
        study_type="optic_nerve",
        study_date="20260101",
        rnfl=RNFLSectors(global_avg=98.0, superior=122.0, inferior=126.0, nasal=74.0, temporal=69.0),
        cup_disc_ratio=0.2,
        vcdr=0.5,
    )


def test_etdrs_grid_uses_one_loinc_code_per_subfield():
    grid = ETDRSGrid(C=251.0, S1=366.0, N1=372.0, I1=363.0, T1=357.0, S2=317.0, N2=333.0, I2=315.0, T2=298.0)
    found = _measurements(build_sr(_macular(cmt_um=251.0, etdrs_grid=grid)))
    expected = {
        "57110-9": 366.0,
        "57111-7": 372.0,
        "57112-5": 363.0,
        "57113-3": 357.0,
        "57114-1": 317.0,
        "57115-8": 333.0,
        "57116-6": 315.0,
        "57117-4": 298.0,
    }
    for code, value in expected.items():
        assert found[code] == [value], code
    # Grosor macular central: el valor propio y el subcampo central de la rejilla
    assert found["57109-1"] == [251.0, 251.0]


def test_rnfl_uses_one_dcm_code_per_sector():
    found = _measurements(build_sr(_optic_nerve()))
    assert found["131264"] == [98.0]
    assert found["131265"] == [126.0]  # inferior
    assert found["131266"] == [122.0]  # superior
    assert found["131267"] == [69.0]  # temporal
    assert found["131268"] == [74.0]  # nasal


def test_cup_disc_ratios_use_real_snomed_concepts():
    found = _measurements(build_sr(_optic_nerve()))
    assert math.isclose(found["247225001"][0], 0.2)
    assert math.isclose(found["370937003"][0], 0.5)


def test_mgcipl_average_uses_private_code():
    sectors = RNFLSectors(global_avg=78.0, superior=82.0, inferior=76.0, nasal=80.0, temporal=75.0)
    found = _measurements(build_sr(_macular(gcl_ipl=sectors)))
    assert found["MGCIPLAVG"] == [78.0]
    assert found["MGCIPLSUP"] == [82.0]
    assert found["MGCIPLINF"] == [76.0]
    assert found["MGCIPLNAS"] == [80.0]
    assert found["MGCIPLTEMP"] == [75.0]
    assert "MGCIPLMIN" not in found


def test_cirrus_mgcipl_is_the_foveal_minimum_not_an_average():
    # El PDF de Cirrus solo trae el mínimo foveal: no debe salir como promedio de sector
    found = _measurements(build_sr(_macular(vendor="zeiss_cirrus", gcl_ipl=RNFLSectors(global_avg=61.0))))
    assert found["MGCIPLMIN"] == [61.0]
    assert "MGCIPLAVG" not in found


def test_quality_uses_image_quality_rating_code():
    found = _measurements(build_sr(_macular(cmt_um=251.0, sqi_mean=0.8)))
    assert found["111029"] == [0.8]
    assert "113061" not in found


def test_biometry_uses_real_snomed_concepts():
    cd = OCTClinicalData(
        noel_id="XXXX20000101",
        laterality="R",
        study_type="biometry",
        study_date="20260101",
        axial_length_mm=23.45,
        cct_um=545.0,
        k1_mm=7.82,
        k2_mm=7.61,
    )
    found = _measurements(build_sr(cd))
    assert found["251692002"] == [23.45]
    assert math.isclose(found["422162007"][0], 0.545)
    # K1/K2 son potencias (SNOMED «Keratometry flat/steep power»): el radio se manda en dioptrías
    assert math.isclose(found["699664006"][0], 337.5 / 7.82, abs_tol=1e-3)
    assert math.isclose(found["699662005"][0], 337.5 / 7.61, abs_tol=1e-3)


def test_no_retired_code_anywhere_in_the_sr():
    grid = ETDRSGrid(C=251.0, S1=366.0, N1=372.0, I1=363.0, T1=357.0, S2=317.0, N2=333.0, I2=315.0, T2=298.0)
    sectors = RNFLSectors(global_avg=78.0, superior=82.0, inferior=76.0, nasal=80.0, temporal=75.0)
    macular = build_sr(_macular(cmt_um=251.0, etdrs_grid=grid, rnfl=sectors, gcl_ipl=sectors, sqi_mean=0.8))
    for sr in (macular, build_sr(_optic_nerve())):
        codes = _all_code_values(sr)
        assert not (codes & RETIRED), codes & RETIRED
        assert "700070005" in codes  # Optical coherence tomography of retina


def _num(code: str, value: float, modifier: str | None = None) -> Dataset:
    item = Dataset()
    item.ValueType = "NUM"
    name = Dataset()
    name.CodeValue = code
    item.ConceptNameCodeSequence = [name]
    measured = Dataset()
    measured.NumericValue = value
    item.MeasuredValueSequence = [measured]
    if modifier:
        mod = Dataset()
        mod.RelationshipType = "HAS CONCEPT MOD"
        mod_name = Dataset()
        mod_name.CodeValue = modifier
        mod.ConceptNameCodeSequence = [mod_name]
        item.ContentSequence = [mod]
    return item


def test_api_still_reads_srs_stored_with_the_retired_codes():
    items = [
        _num("422453003", 251.0),
        _num("422995006", 122.0, modifier="264217000"),  # sector: no es el global
        _num("422995006", 98.0),
        _num("113061", 0.8),
        _num("363932005", 0.2),
        _num("363930007", 0.5),
    ]
    results: dict = {}
    api._traverse_content(items, results)
    assert results == {"cmt_um": 251.0, "rnfl_global": 98.0, "sqi_mean": 0.8, "cdr": 0.2, "vcdr": 0.5}


def test_api_reads_the_corrected_codes():
    macular = build_sr(_macular(cmt_um=251.0, sqi_mean=0.8))
    results: dict = {}
    api._traverse_content(list(macular.ContentSequence), results)
    assert results["cmt_um"] == 251.0
    assert results["sqi_mean"] == 0.8

    results = {}
    api._traverse_content(list(build_sr(_optic_nerve()).ContentSequence), results)
    assert results["rnfl_global"] == 98.0  # el promedio, no un sector
    assert math.isclose(results["cdr"], 0.2)
    assert math.isclose(results["vcdr"], 0.5)


def test_verify_sr_finds_the_corrected_cmt_code():
    sr = build_sr(_macular(cmt_um=251.0))
    assert "57109-1" in _find_codes_in_content(sr)


def test_verify_sr_accepts_new_and_previously_stored_codes(tmp_path):
    from transducin.verify_sr import verify_sr

    path = tmp_path / "sr.dcm"
    build_sr(_macular(cmt_um=251.0), output_path=path)
    status = {r.name: r.status for r in verify_sr(path)}
    assert status["Código 57109-1"] == "PASS"
    assert status["Al menos 1 código de medición"] == "PASS"

    # Un SR ya guardado: mismo archivo con el código que se emitía antes
    import pydicom

    ds = pydicom.dcmread(path)

    def retire(seq):
        for item in seq:
            for name in item.get("ConceptNameCodeSequence", []):
                if name.CodeValue == "57109-1":
                    name.CodeValue = "422453003"
            retire(item.get("ContentSequence", []))

    retire(ds.ContentSequence)
    ds.save_as(path)
    status = {r.name: r.status for r in verify_sr(path)}
    assert status["Código 57109-1"] == "PASS"


def test_macular_rnfl_uses_private_codes_not_disc_codes():
    """La capa de fibras de un cubo macular no puede confundirse con la RNFL del disco."""
    sectors = RNFLSectors(global_avg=40.0, superior=45.0, inferior=44.0, nasal=30.0, temporal=20.0)
    found = _measurements(build_sr(_macular(rnfl=sectors)))
    assert found["MRNFLAVG"] == [40.0]
    assert found["MRNFLSUP"] == [45.0]
    assert found["MRNFLINF"] == [44.0]
    assert found["MRNFLNAS"] == [30.0]
    assert found["MRNFLTEMP"] == [20.0]
    assert not {"131264", "131265", "131266", "131267", "131268"} & set(found)


def test_disc_rnfl_never_uses_macular_codes():
    found = _measurements(build_sr(_optic_nerve()))
    assert not any(code.startswith("MRNFL") for code in found)


def _wide_3d(**extra) -> OCTClinicalData:
    return OCTClinicalData(
        noel_id="XXXX20000101",
        vendor="optopol_revo",
        laterality="R",
        study_type="wide_3d",
        study_date="20261210",
        **extra,
    )


def test_wide_3d_reports_macula_and_disc_like_the_revo():
    """Revo «Widefield 3D»: el reporte del equipo trae ETDRS y medidas de disco a la vez."""
    grid = ETDRSGrid(C=415.0, S1=375.0, N1=428.0, I1=354.0, T1=381.0)
    rnfl = RNFLSectors(global_avg=45.0, superior=43.0, inferior=48.0, nasal=37.0, temporal=52.0)
    found = _measurements(build_sr(_wide_3d(cmt_um=415.0, etdrs_grid=grid, rnfl=rnfl, cup_disc_ratio=0.05)))
    assert found["57110-9"] == [375.0]
    assert found["131264"] == [45.0]  # RNFL peripapilar, no macular
    assert math.isclose(found["247225001"][0], 0.05)
    assert not any(code.startswith("MRNFL") for code in found)


def test_low_quality_disc_is_flagged_suboptimal():
    sr = build_sr(_wide_3d(rnfl=RNFLSectors(global_avg=45.0), cup_disc_ratio=0.05, low_quality=True))
    assert "111069" in _all_code_values(sr)  # DCM «Image quality is suboptimal»


def test_good_quality_disc_is_not_flagged():
    sr = build_sr(_optic_nerve())
    assert "111069" not in _all_code_values(sr)
