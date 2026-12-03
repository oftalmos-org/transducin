# SPDX-License-Identifier: Apache-2.0
"""Pruebas de dicom_text_nulls (ADR-048). Solo bytes sintéticos, sin archivos reales."""

from __future__ import annotations

import io
from collections import Counter

import pydicom
import pytest
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian

from transducin.dicom_text_nulls import clean_dataset, clean_value

LOTE_ZEISS = b"ZEISS\x00\x00 "
FECHA_BASURA = b"20240131\x00\x16\x13\x00\x00!\x13"
# El constructor sintético avisa de los valores sucios a propósito.
pytestmark = pytest.mark.filterwarnings("ignore:Invalid value for VR")

PIXELES = bytes([0, 1, 0, 0, 255, 0, 0, 7])


# ── Regla sobre valores ──────────────────────────────────────────────────────


def test_relleno_final_de_nulos():
    # corta → b"ZEISS", sin espacios finales → 5 bytes → relleno con espacio
    assert clean_value(LOTE_ZEISS, "LO") == b"ZEISS "


def test_cadena_c_con_basura_de_memoria():
    assert clean_value(FECHA_BASURA, "DA") == b"20240131"


def test_ui_se_rellena_con_nulo():
    assert clean_value(b"1.2.3\x00\x7f\x01", "UI") == b"1.2.3\x00"


@pytest.mark.parametrize("vr", ["LO", "DA", "UI", "PN"])
def test_resultado_sin_nulos_internos_y_par(vr):
    for raw in (LOTE_ZEISS, FECHA_BASURA, b"\x00basura", b"A\x00"):
        out = clean_value(raw, vr)
        assert len(out) % 2 == 0
        assert b"\x00" not in (out.rstrip(b"\x00") if vr == "UI" else out)


# ── Dataset completo, ida y vuelta por bytes ─────────────────────────────────


def _dataset_sintetico(transfer_syntax=ExplicitVRLittleEndian) -> bytes:
    """DICOM sintético con los patrones del Cirrus. Ningún dato real."""
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.TransferSyntaxUID = transfer_syntax
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.77.1.5.4"
    ds.SOPInstanceUID = "1.2.3.4"
    ds.add_new(0x00080020, "DA", FECHA_BASURA)  # StudyDate
    ds.add_new(0x00080070, "LO", LOTE_ZEISS)  # Manufacturer
    ds.add_new(0x00100010, "PN", b"PRUEBA^SINTETICA\x00\x00x")  # PatientName
    ds.add_new(0x00200010, "SH", b"LIMPIO")  # StudyID, ya limpio
    ds.add_new(0x0020000E, "UI", b"1.2.3.5\x00\x16\x13")  # SeriesInstanceUID
    # Privado CZM: debe quedar idéntico, con su 0x00
    ds.add_new(0x00570010, "LO", b"CZM")
    ds.add_new(0x00571015, "LO", b"Right Eye\x00")
    # SQ anidada, dos niveles
    hoja = Dataset()
    hoja.add_new(0x00080104, "LO", b"OCT\x00\x01\x02")  # CodeMeaning
    item = Dataset()
    item.add_new(0x00080100, "SH", b"123\x00\x01")  # CodeValue
    item.add_new(0x00400260, "SQ", [hoja])
    ds.add_new(0x00400260, "SQ", [item])  # PerformedProtocolCodeSequence
    ds.add_new(0x7FE00010, "OB", PIXELES)
    buf = io.BytesIO()
    pydicom.dcmwrite(buf, ds, enforce_file_format=True)
    return buf.getvalue()


def _ida_y_vuelta(datos: bytes) -> tuple[Dataset, Counter]:
    ds = pydicom.dcmread(io.BytesIO(datos))
    cambios = clean_dataset(ds)
    out = io.BytesIO()
    pydicom.dcmwrite(out, ds)
    return pydicom.dcmread(io.BytesIO(out.getvalue())), cambios


def _raw(ds: Dataset, tag: int) -> bytes:
    return bytes(ds.get_item(tag).value)


@pytest.mark.parametrize("ts", [ExplicitVRLittleEndian, ImplicitVRLittleEndian])
def test_dataset_limpio(ts):
    r, cambios = _ida_y_vuelta(_dataset_sintetico(ts))

    assert _raw(r, 0x00080020) == b"20240131"
    assert _raw(r, 0x00080070) == b"ZEISS "
    assert _raw(r, 0x00100010) == b"PRUEBA^SINTETICA"
    assert _raw(r, 0x0020000E) == b"1.2.3.5\x00"
    # Lo que ya estaba limpio no cambia
    assert _raw(r, 0x00200010) == b"LIMPIO"
    assert _raw(r, 0x00080018) == bytes(pydicom.dcmread(io.BytesIO(_dataset_sintetico(ts))).get_item(0x00080018).value)

    assert len(cambios) == 6  # DA, LO, PN, UI + 2 dentro de la SQ
    assert all(" " in k for k in cambios)  # claves "tag keyword VR", sin valores


@pytest.mark.parametrize("ts", [ExplicitVRLittleEndian, ImplicitVRLittleEndian])
def test_sq_anidada_se_limpia(ts):
    r, _ = _ida_y_vuelta(_dataset_sintetico(ts))
    item = r[0x00400260].value[0]
    assert _raw(item, 0x00080100) == b"123 "
    assert _raw(item[0x00400260].value[0], 0x00080104) == b"OCT "


@pytest.mark.parametrize("ts", [ExplicitVRLittleEndian, ImplicitVRLittleEndian])
def test_privado_y_pixeles_intactos(ts):
    r, _ = _ida_y_vuelta(_dataset_sintetico(ts))
    assert _raw(r, 0x00571015) == b"Right Eye\x00"
    assert _raw(r, 0x7FE00010) == PIXELES


def test_idempotente():
    r, _ = _ida_y_vuelta(_dataset_sintetico())
    buf = io.BytesIO()
    pydicom.dcmwrite(buf, r)
    r2, cambios2 = _ida_y_vuelta(buf.getvalue())
    assert not cambios2
    assert _raw(r2, 0x00080070) == b"ZEISS "


def test_elemento_ya_convertido_tambien_se_limpia():
    ds = pydicom.dcmread(io.BytesIO(_dataset_sintetico()))
    _ = ds.Manufacturer  # fuerza la conversión del elemento crudo a str
    clean_dataset(ds)
    assert ds.Manufacturer == "ZEISS"


# ── Punto de subida: el C-STORE del watcher nunca envía 0x00 ──────────────────


def test_cstore_del_watcher_envia_texto_limpio(tmp_path, monkeypatch):
    pynetdicom = pytest.importorskip("pynetdicom")
    from transducin import hot_folder_watcher as hw

    enviados: list[Dataset] = []

    class _Status:
        Status = 0x0000

    class _Assoc:
        is_established = True

        def send_c_store(self, ds):
            enviados.append(ds)
            return _Status()

        def release(self):
            pass

    class _AE:
        def __init__(self, *a, **k):
            self.requested_contexts = []

        def associate(self, *a, **k):
            return _Assoc()

    monkeypatch.setattr(pynetdicom, "AE", _AE)
    f = tmp_path / "sintetico.dcm"
    f.write_bytes(_dataset_sintetico())

    assert hw._cstore(f, retries=1)
    ds = enviados[0]
    assert ds.Manufacturer == "ZEISS"
    assert ds.StudyDate == "20240131"
    assert _raw(ds, 0x00571015) == b"Right Eye\x00"
