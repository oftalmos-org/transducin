# SPDX-License-Identifier: Apache-2.0
"""Diagnóstico (solo lectura): qué par de capas y qué rejilla reproduce el análisis ganglionar del Revo.

Uso: python scripts/diag_ganglionar.py ARCHIVO.opt OD|OS [ARCHIVO.opt OD|OS ...]
Imprime, por cada espesor candidato (pares de contornos) y cada rejilla, el promedio, el mínimo y los 6 sectores
(S, SN, IN, I, IT, ST). No imprime nombres ni IDs.
"""

import sys

import numpy as np

from transducin.etdrs import REVO_VALIDATED
from transducin.revo_opt_reader import extract_layer, find_foveal_pit, parse_octparams, parse_opt_chunks

PAIRS = [
    ("NFL-TOP (NFL)", "TOP", "NFL"),
    ("GCL-NFL (GCL)", "NFL", "GCL"),
    ("IPL-NFL (GCL+IPL)", "NFL", "IPL"),
    ("IPL-TOP (GCC)", "TOP", "IPL"),
    ("INL-GCL (actual mGCIPL)", "GCL", "INL"),
]
# (nombre, radio vertical interno, horizontal interno, vertical externo, horizontal externo) en µm
GRIDS = [
    ("elipse 0.5x0.6-2.0x2.4", 500, 600, 2000, 2400),
    ("elipse 0.5x0.6-1.75x2.1", 500, 600, 1750, 2100),
    ("circulo 0.5-2.0", 500, 500, 2000, 2000),
    ("circulo 0.5-2.5", 500, 500, 2500, 2500),
    ("circulo 0.5-3.0 (actual)", 500, 500, 3000, 3000),
]


def analyse(path, lat):
    raw = open(path, "rb").read()
    chunks = parse_opt_chunks(raw)
    p = parse_octparams(raw, chunks)
    layers = {n: extract_layer(raw, chunks, n) for n in ("TOP", "NFL", "GCL", "IPL", "INL", "BM")}
    fov = find_foveal_pit(layers["TOP"], layers["BM"], p)
    n_b, n_a = layers["TOP"].shape
    b0, a0 = (fov["b"], fov["a"]) if fov else (n_b / 2, n_a / 2)
    bs = p["scan_width_mm"] * 1000.0 / n_b
    B, A = np.meshgrid((np.arange(n_b) - b0) * bs, (np.arange(n_a) - a0) * p["lateral_um"], indexing="ij")
    right = lat.upper() in ("R", "OD")
    toward_nasal = REVO_VALIDATED.ascan_toward_nasal_od if right else REVO_VALIDATED.ascan_toward_nasal_os
    x_nasal = A if toward_nasal else -A
    ang = np.degrees(np.arctan2(-B, x_nasal)) % 360  # 0 = nasal, 90 = superior
    sectors = {"S": (60, 120), "SN": (0, 60), "IN": (300, 360), "I": (240, 300), "IT": (180, 240), "ST": (120, 180)}
    print(f"\n== {lat} {n_b}x{n_a} {p['scan_width_mm']} mm, fovea={'si' if fov else 'centro'} ==")
    for label, a, b in PAIRS:
        if layers[a] is None or layers[b] is None:
            print(label, "sin capa")
            continue
        th = (layers[b] - layers[a]) * p["axial_um"]
        valid = (th > 0) & (th < 300)
        for gname, rvi, rhi, rvo, rho in GRIDS:
            e_in = (B / rvi) ** 2 + (A / rhi) ** 2
            e_out = (B / rvo) ** 2 + (A / rho) ** 2
            ring = (e_in >= 1) & (e_out < 1) & valid
            if ring.sum() < 50:
                continue
            vals = {k: float(th[ring & (ang >= lo) & (ang < hi)].mean()) for k, (lo, hi) in sectors.items()}
            print(
                f"{label:26s} {gname:26s} prom={th[ring].mean():6.1f} min={np.percentile(th[ring], 1):5.1f} "
                + " ".join(f"{k}={v:5.1f}" for k, v in vals.items())
            )


if __name__ == "__main__":
    args = sys.argv[1:]
    for i in range(0, len(args), 2):
        analyse(args[i], args[i + 1])
