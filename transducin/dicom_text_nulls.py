# SPDX-License-Identifier: Apache-2.0
"""
dicom_text_nulls.py
Quita los bytes 0x00 de los atributos PÚBLICOS de texto de un DICOM (ADR-048).

Algunos equipos (Zeiss Cirrus HD-OCT, en el 94–100 % de sus instancias) escriben
los valores de texto como cadenas de C: el valor, un 0x00 y después basura de
memoria. Orthanc lo acepta, pero el Postgres de DCM4CHEE rechaza 0x00 en texto
(SQLState 22021) y el C-STORE vuelve con 0110H (ADR-047).

Regla (decisión del titular, ADR-048):
  1. cortar en el primer 0x00 (lo que sigue es basura, no parte del valor);
  2. quitar los espacios finales;
  3. rellenar a longitud par: UI con 0x00, el resto con espacio.

Alcance: solo VR de texto (AE AS CS DA DS DT IS LO LT PN SH ST TM UC UI UR UT),
recursando en las SQ. No toca el grupo 0x7FE0 (píxeles) ni los tags privados
(p. ej. las mediciones CZM de Cirrus), ni valores sin 0x00 (quedan idénticos
byte a byte). Un UI que solo trae el 0x00 final de relleno es legal y no cambia.

Es general: no depende del fabricante. Nunca registra valores, solo tags.
"""

from __future__ import annotations

from collections import Counter

from pydicom.datadict import dictionary_VR, keyword_for_tag
from pydicom.dataelem import RawDataElement
from pydicom.dataset import Dataset

TEXT_VRS = frozenset(
    {"AE", "AS", "CS", "DA", "DS", "DT", "IS", "LO", "LT", "PN", "SH", "ST", "TM", "UC", "UI", "UR", "UT"}
)


def strip_c_string(value: bytes) -> bytes:
    """Corta en el primer 0x00 y quita los espacios finales. Sin ajustar paridad."""
    return value.split(b"\x00", 1)[0].rstrip(b" ")


def pad_even(value: bytes, vr: str) -> bytes:
    """DICOM exige longitud par: UI se rellena con 0x00, el resto con espacio."""
    if len(value) % 2 == 0:
        return value
    return value + (b"\x00" if vr == "UI" else b" ")


def clean_value(value: bytes, vr: str) -> bytes:
    """Valor crudo → valor sin 0x00 internos y de longitud par."""
    return pad_even(strip_c_string(value), vr)


def _needs_cleaning(value: bytes, vr: str) -> bool:
    # En UI el 0x00 final es el relleno legal: solo cuenta un 0x00 antes del final.
    body = value.rstrip(b"\x00") if vr == "UI" else value
    return b"\x00" in body


def _element_vr(elem, tag) -> str | None:
    vr = getattr(elem, "VR", None)
    if vr:
        return str(vr)
    # Implicit VR: el elemento crudo no trae VR; para tags públicos lo da el diccionario.
    try:
        return dictionary_VR(tag)
    except KeyError:
        return None


def clean_dataset(ds: Dataset, changes: Counter | None = None) -> Counter:
    """Limpia ``ds`` (y su ``file_meta``) en sitio.

    Devuelve un Counter ``"(gggg,eeee) Keyword VR" → n`` con los atributos
    cambiados; nunca incluye valores.

    Llamar justo después de ``dcmread`` y antes de leer atributos: así los
    elementos siguen crudos y se trabaja sobre los bytes tal como vienen del
    equipo. Los elementos ya convertidos (str) también se limpian con la misma
    regla; pydicom rellena la paridad al escribir.
    """
    if changes is None:
        changes = Counter()
    meta = getattr(ds, "file_meta", None)
    if isinstance(meta, Dataset) and meta is not ds:
        _clean(meta, changes)
    _clean(ds, changes)
    return changes


def _clean(ds: Dataset, changes: Counter) -> None:
    for tag in list(ds.keys()):
        if tag.group == 0x7FE0 or tag.is_private:
            continue
        elem = ds.get_item(tag)
        vr = _element_vr(elem, tag)
        if vr == "SQ":
            for item in ds[tag].value or []:
                _clean(item, changes)
            continue
        if vr not in TEXT_VRS:
            continue

        if isinstance(elem, RawDataElement):
            raw = elem.value
            if not raw or not _needs_cleaning(bytes(raw), vr):
                continue
            new = clean_value(bytes(raw), vr)
            ds._dict[tag] = elem._replace(value=new, length=len(new))
        else:
            val = elem.value
            if not isinstance(val, str) or "\x00" not in (val.rstrip("\x00") if vr == "UI" else val):
                continue
            elem.value = val.split("\x00", 1)[0].rstrip(" ")

        changes[f"{tag} {keyword_for_tag(tag) or '?'} {vr}"] += 1
