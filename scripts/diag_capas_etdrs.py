# SPDX-License-Identifier: Apache-2.0
"""Diagnóstico (solo lectura): qué contornos reproducen «Espesor retinal interno / externo» y «MZ/EZ-RPE» del Revo.

Uso: python scripts/diag_capas_etdrs.py ARCHIVO.opt OD|OS [...]
Para cada par de contornos imprime el promedio ETDRS (C, S1 N1 I1 T1, S2 N2 I2 T2) y el mínimo del subcampo central.
"""

import sys

import numpy as np

from transducin.etdrs import REVO_VALIDATED
from transducin.revo_opt_reader import (
    _extract_layer_with_fallback,
    compute_etdrs,
    extract_layer,
    find_foveal_pit,
    parse_octparams,
    parse_opt_chunks,
)

PAIRS = [
    ("interna TOP-IPL", "TOP", "IPL"),
    ("interna TOP-INL", "TOP", "INL"),
    ("interna TOP-OPL", "TOP", "OPL"),
    ("externa IPL-BM", "IPL", "BM"),
    ("externa INL-BM", "INL", "BM"),
    ("externa OPL-BM", "OPL", "BM"),
    ("EZ ELM-BM", "ELM", "BM"),
    ("EZ EZOS-BM", "EZOS", "BM"),
    ("EZ EZOS-ISOS", "EZOS", "ISOS"),
    ("EZ ELM-ISOS", "ELM", "ISOS"),
    ("EZ ONL-BM", "ONL", "BM"),
]


def analyse(path, lat):
    raw = open(path, "rb").read()  # noqa: SIM115
    ch = parse_opt_chunks(raw)
    p = parse_octparams(raw, ch)
    names = {n for _, a, b in PAIRS for n in (a, b)}
    L = {n: extract_layer(raw, ch, n) for n in names}
    L["BM"] = _extract_layer_with_fallback(raw, ch, "BM", "BOTTOM")
    fov = find_foveal_pit(L["TOP"], L["BM"], p)
    center = (fov["b"], fov["a"]) if fov else None
    print(f"\n== {lat} contornos presentes: {sorted(k for k, v in L.items() if v is not None)}")
    n_b, n_a = L["TOP"].shape
    b0, a0 = center if center else (n_b / 2, n_a / 2)
    bs = p["scan_width_mm"] * 1000 / n_b
    B, A = np.meshgrid((np.arange(n_b) - b0) * bs, (np.arange(n_a) - a0) * p["lateral_um"], indexing="ij")
    central = np.hypot(B, A) < 500
    for label, a, b in PAIRS:
        if L.get(a) is None or L.get(b) is None:
            print(f"{label:16s} sin capa")
            continue
        g = compute_etdrs(L[a], L[b], p, laterality=lat, center=center, orientation=REVO_VALIDATED)
        th = (L[b] - L[a]) * p["axial_um"]
        m = central & (th > 0) & (th < 800)
        mn = float(th[m].min()) if m.any() else float("nan")
        vals = [g.C, g.S1, g.N1, g.I1, g.T1, g.S2, g.N2, g.I2, g.T2] if g else []
        print(
            f"{label:16s} " + " ".join(f"{v:6.1f}" if v is not None else "   -  " for v in vals) + f" | min C {mn:.0f}"
        )


if __name__ == "__main__":
    a = sys.argv[1:]
    for i in range(0, len(a), 2):
        analyse(a[i], a[i + 1])
