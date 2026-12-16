# SPDX-License-Identifier: Apache-2.0
"""Diagnóstico (solo lectura): tomas S0..S9, OCTPARAMS, BPARAMS, LI* y T* de la biometría Revo.

Uso: python scripts/diag_biometria.py ARCHIVO.opt
Imprime solo números (sin nombres ni IDs).
"""

import struct
import sys

import numpy as np

from transducin.revo_opt_reader import _decompress_block, parse_octparams, parse_opt_chunks


def payload(raw, c):
    blk = raw[c["offset"] : c["offset"] + c["real_size"]]
    return _decompress_block(blk) or blk


def main(path):
    raw = open(path, "rb").read()  # noqa: SIM115
    ch = parse_opt_chunks(raw)
    print("OCTPARAMS", parse_octparams(raw, ch))
    print("chunks:", ", ".join(f"{k}:{v['real_size']}" for k, v in ch.items()))
    for i in range(10):
        c = ch.get(f"S{i}")
        if not c:
            continue
        d = payload(raw, c)
        vals = []
        off = 1
        while off + 9 <= len(d):
            vals.append((struct.unpack_from("<d", d, off)[0], d[off + 8]))
            off += 9
        print(f"S{i} valida={d[0]} len={len(d)} " + " ".join(f"{v:.4f}[{m}]" for v, m in vals))
    for name in ("LIB", "LIC", "LIF", "LIR", "CEP", "WTW", "BPARAMS", "TOMOSQIR", "TOMOSQIC"):
        c = ch.get(name)
        if not c:
            continue
        d = payload(raw, c)
        print(f"{name} len={len(d)} hex={d[:96].hex()}")
        if len(d) % 8 == 0 and len(d) <= 256:
            print("   f64:", np.round(np.frombuffer(d, "<f8"), 5).tolist())
        if len(d) % 4 == 0 and len(d) <= 512:
            print("   f32:", np.round(np.frombuffer(d[: len(d) // 4 * 4], "<f4"), 5).tolist())
    for name, c in ch.items():
        if name.startswith("T") and name[1:].isdigit():
            d = payload(raw, c)
            w, h = struct.unpack_from("<II", d, 0) if len(d) >= 8 else (0, 0)
            print(f"{name} len={len(d)} cabecera {w}x{h}")


if __name__ == "__main__":
    main(sys.argv[1])
