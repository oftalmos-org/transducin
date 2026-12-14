# SPDX-License-Identifier: Apache-2.0
"""Revo: no medir disco con señal mala o sin disco marcado (hallazgo 10-dic-2026)."""

import numpy as np

from transducin.opt_extractor import disc_quality_problem


def test_good_disc_is_measured():
    assert disc_quality_problem(np.full(256, 0.8, dtype=np.float32), True) == ""


def test_low_mean_sqi_is_not_measured():
    # cubos reales con 100 % de cortes < 0.5 daban C/D 0.01 con RNFL 46 µm
    assert disc_quality_problem(np.full(256, 0.27, dtype=np.float32), True) == "low_signal_quality"


def test_most_frames_bad_is_not_measured():
    sqi = np.concatenate([np.full(60, 0.9), np.full(196, 0.45)]).astype(np.float32)  # media 0.55, 77 % malos
    assert disc_quality_problem(sqi, True) == "low_signal_quality"


def test_few_bad_frames_still_measured():
    sqi = np.concatenate([np.full(240, 0.62), np.full(16, 0.3)]).astype(np.float32)  # 6 % malos, como los buenos
    assert disc_quality_problem(sqi, True) == ""


def test_disc_not_marked_is_not_measured():
    assert disc_quality_problem(np.full(192, 0.83, dtype=np.float32), False) == "disc_not_marked"


def test_missing_sqi_falls_back_to_markers():
    assert disc_quality_problem(None, True) == ""
