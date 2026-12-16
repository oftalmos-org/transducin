# SPDX-License-Identifier: Apache-2.0
"""Diagnóstico 2 (solo lectura): SimK del Revo con varios métodos.

Escala axial de la córnea = axial_um / N (N = 1.376 o 1.369); 16 meridianos cada 11.25° (cortes 0–15).
Métodos por meridiano:
  circ3   círculo ajustado en |x| ≤ 1.5 mm
  axial15 radio axial (r·√(1+z'²)/z') a r = 1.5 mm, de un polinomio par z = a + b x² + c x⁴ (|x| ≤ 2.5 mm)
  axial10 lo mismo a r = 1.0 mm
Luego ajuste sinusoidal K(θ) = Km + A·cos(2(θ − α)) → Kf, Ks y eje plano.
Uso: python scripts/diag_topografia2.py ARCHIVO.opt [...]
"""

import sys

import numpy as np

from transducin.revo_opt_reader import _extract_layer_with_fallback, extract_layer, parse_octparams, parse_opt_chunks

N_KER = 337.5


def circle_r(x, z):
    A = np.column_stack([x, z, np.ones_like(x)])
    (D, E, F), *_ = np.linalg.lstsq(A, -(x**2 + z**2), rcond=None)
    return float(np.sqrt(D**2 / 4 + E**2 / 4 - F))


def axial_r(x, z, r_eval, fit_half):
    ok = np.abs(x) <= fit_half
    xx, zz = x[ok], z[ok]
    # centrar en el ápex con un primer ajuste cuadrático con término lineal
    c2, c1, _ = np.polyfit(xx, zz, 2)
    x0 = -c1 / (2 * c2)
    u = xx - x0
    A = np.column_stack([np.ones_like(u), u**2, u**4])
    (_a, b, c), *_ = np.linalg.lstsq(A, zz, rcond=None)
    out = []
    for s in (-1, 1):
        r = s * r_eval
        dz = 2 * b * r + 4 * c * r**3
        out.append(abs(r) * np.sqrt(1 + dz**2) / abs(dz))
    return float(np.mean(out))


def sinus(theta_deg, K):
    t = np.radians(theta_deg)
    A = np.column_stack([np.ones_like(t), np.cos(2 * t), np.sin(2 * t)])
    (m, a, b), *_ = np.linalg.lstsq(A, K, rcond=None)
    amp = np.hypot(a, b)
    steep_axis = (np.degrees(np.arctan2(b, a)) / 2) % 180
    return m - amp, m + amp, (steep_axis + 90) % 180, m


def analyse(path):
    raw = open(path, "rb").read()  # noqa: SIM115
    ch = parse_opt_chunks(raw)
    p = parse_octparams(raw, ch)
    top = extract_layer(raw, ch, "TOP")
    bot = _extract_layer_with_fallback(raw, ch, "BOTTOM", "BM")
    n_a = top.shape[1]
    x = (np.arange(n_a) - (n_a - 1) / 2) * p["lateral_um"] / 1000.0
    theta = np.arange(16) * 11.25
    print(f"\n== ancho {p['scan_width_mm']} mm, lateral {p['lateral_um']:.3f} µm")
    for n in (1.376, 1.369):
        s = p["axial_um"] / 1000.0 / n
        res = {"circ3": [], "axial15": [], "axial10": [], "post_circ3": []}
        for k in range(16):
            v = top[k] > 0
            z = top[k] * s
            res["circ3"].append(circle_r(x[v & (np.abs(x) <= 1.5)], z[v & (np.abs(x) <= 1.5)]))
            res["axial15"].append(axial_r(x[v], z[v], 1.5, 2.5))
            res["axial10"].append(axial_r(x[v], z[v], 1.0, 2.0))
            vb = bot[k] > 0
            zb = bot[k] * s
            res["post_circ3"].append(circle_r(x[vb & (np.abs(x) <= 1.5)], zb[vb & (np.abs(x) <= 1.5)]))
        for name in ("circ3", "axial15", "axial10"):
            K = N_KER / np.array(res[name])
            kf, ks, ax, km = sinus(theta, K)
            print(f"N={n} {name:8s} Kf {kf:.2f} @{ax:.0f}°  Ks {ks:.2f}  Km {km:.2f}  cyl {kf - ks:.2f}")
        Rb = np.array(res["post_circ3"])
        Kb = (1.336 - 1.376) * 1000 / Rb
        kf, ks, ax, km = sinus(theta, Kb)
        print(f"N={n} posterior    Kavg {km:.2f}  (R medio {np.mean(Rb):.2f} mm)")
        # excentricidad: cónica sobre todos los meridianos, |x| ≤ 3 y ≤ 4 mm
        for half in (3.0, 4.0):
            es = []
            for k in range(16):
                v = (top[k] > 0) & (np.abs(x) <= half)
                z = top[k][v] * s
                z = z - z.min()
                A = np.column_stack([2 * z, -(z**2)])
                (_r, pq), *_ = np.linalg.lstsq(A, x[v] ** 2, rcond=None)
                es.append(1 - pq)  # e² = 1 − p
            e2 = float(np.median(es))
            print(f"N={n} ecc zona {2 * half:.0f} mm: e {np.sqrt(max(e2, 0)):.2f}")
        c = n_a // 2
        th = (bot[:16, c - 5 : c + 5] - top[:16, c - 5 : c + 5]).mean(axis=1) * p["axial_um"] / n
        print(f"N={n} CCT mediana {np.median(th):.1f} µm")


if __name__ == "__main__":
    for a in sys.argv[1:]:
        analyse(a)
