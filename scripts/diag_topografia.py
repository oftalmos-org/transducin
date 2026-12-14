# SPDX-License-Identifier: Apache-2.0
"""Diagnóstico (solo lectura): K, excentricidad y paquimetría desde las superficies de la topografía Revo.

Uso: python scripts/diag_topografia.py ARCHIVO.opt [ARCHIVO.opt ...]
Para cada meridiano (B-scan) ajusta un círculo a la superficie anterior (TOP) y posterior (BOTTOM) en varias zonas
y escalas, y da Kf/Ks/ejes, K posterior y CCT. No imprime nombres ni IDs.
"""

import sys

import numpy as np

from transducin.revo_opt_reader import _extract_layer_with_fallback, extract_layer, parse_octparams, parse_opt_chunks

N_KER = 1.3375  # índice queratométrico (SimK)
N_COR, N_AQ = 1.376, 1.336


def circle_fit(x, z):
    """Radio por mínimos cuadrados de x² + z² + D x + E z + F = 0."""
    A = np.column_stack([x, z, np.ones_like(x)])
    b = -(x**2 + z**2)
    (D, E, F), *_ = np.linalg.lstsq(A, b, rcond=None)
    return float(np.sqrt(D**2 / 4 + E**2 / 4 - F))


def conic_q(x, z):
    """Ajuste x² = 2 R z − (1 + Q) z² con z desde el ápex. Devuelve R, Q."""
    A = np.column_stack([2 * z, -(z**2)])
    (R, p), *_ = np.linalg.lstsq(A, x**2, rcond=None)
    return float(R), float(p - 1)


def analyse(path):
    raw = open(path, "rb").read()  # noqa: SIM115
    ch = parse_opt_chunks(raw)
    p = parse_octparams(raw, ch)
    top = extract_layer(raw, ch, "TOP")
    bot = _extract_layer_with_fallback(raw, ch, "BOTTOM", "BM")
    n_b, n_a = top.shape
    print(
        f"\n== {n_b}x{n_a} ancho {p['scan_width_mm']} mm axial {p['axial_um']:.3f} µm/px lateral {p['lateral_um']:.3f}"
    )
    x_all = (np.arange(n_a) - (n_a - 1) / 2) * p["lateral_um"] / 1000.0  # mm
    for scale_name, s_air in (("axial tal cual", 1.0), ("axial x1.376", N_COR)):
        for zone in (3.0, 4.0):
            rows = []
            for k in range(n_b):
                zt = top[k] * p["axial_um"] / 1000.0 * s_air
                ok = (top[k] > 0) & (np.abs(x_all) <= zone / 2)
                if ok.sum() < 20:
                    rows.append(np.nan)
                    continue
                rows.append(circle_fit(x_all[ok], zt[ok]))
            R = np.array(rows)
            K = (N_KER - 1) * 1000 / R
            i_f, i_s = int(np.nanargmin(K)), int(np.nanargmax(K))
            print(
                f"[{scale_name}, zona {zone} mm] R(mm) por meridiano: "
                + " ".join(f"{r:.2f}" for r in R)
                + f"\n   Kf {K[i_f]:.2f} D (corte {i_f}), Ks {K[i_s]:.2f} D (corte {i_s}), Kavg {np.nanmean(K):.2f}"
            )
        # excentricidad con conic en 6 y 8 mm, ápex por meridiano
        qs = []
        for k in range(n_b):
            zt = top[k] * p["axial_um"] / 1000.0 * s_air
            ok = (top[k] > 0) & (np.abs(x_all) <= 3.0)
            if ok.sum() < 20:
                continue
            z = zt[ok] - zt[ok].min()
            R, Q = conic_q(x_all[ok], z)
            qs.append(Q)
        q = float(np.median(qs))
        print(f"   Q mediana (6 mm) {q:.2f} -> e {np.sqrt(max(-q, 0)):.2f}")
    # CCT en el ápex del corte central de cada meridiano
    c = n_a // 2
    th = (bot[:, c - 5 : c + 5] - top[:, c - 5 : c + 5]).mean(axis=1) * p["axial_um"]
    print("CCT por meridiano (µm, axial tal cual): " + " ".join(f"{t:.0f}" for t in th))
    print(
        f"CCT mediana {np.median(th):.1f} µm; x1/1.376 = {np.median(th) / N_COR:.1f}; x1.376 = {np.median(th) * N_COR:.1f}"
    )
    # posterior (sin corregir refracción; zona 3 mm)
    rows = []
    for k in range(n_b):
        zb = bot[k] * p["axial_um"] / 1000.0
        ok = (bot[k] > 0) & (np.abs(x_all) <= 1.5)
        rows.append(circle_fit(x_all[ok], zb[ok]) if ok.sum() >= 20 else np.nan)
    Rb = np.array(rows)
    Kb = (N_AQ - N_COR) * 1000 / Rb
    print("Posterior R(mm): " + " ".join(f"{r:.2f}" for r in Rb) + f"  Kavg {np.nanmean(Kb):.2f} D")
    for name in ("TOPOCOREL", "CUSTOMPARAMS", "APARAMS"):
        print(name, "presente" if name in ch else "no")


if __name__ == "__main__":
    for a in sys.argv[1:]:
        analyse(a)
