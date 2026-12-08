"""
tests/test_revo_watcher.py — comportamiento de revo_watcher ante fallos de Orthanc.

Sin PHI y sin red: todo acceso a Orthanc está simulado (urlopen bloqueado).
Compatible con pytest y con `python -m unittest`.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import transducin.revo_watcher as revo


def _no_network(*a, **k):
    raise AssertionError("acceso de red no permitido en tests")


def _fake_cd():
    return SimpleNamespace(
        noel_id="TEST0001",
        patient_name="TEST^SYNTH",
        patient_dob="19000101",
        laterality="R",
        study_type="bmetr",
        study_date="20260101",
        study_time="",
        extraction_confidence="confirmed",
        has_measurements=lambda: True,
    )


def _fake_build_sr(cd, reference_dataset=None, output_path=None, study_instance_uid=None):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"synthetic")


class RevoMoveOnUploadTests(unittest.TestCase):
    def _run(self, upload_ok: bool):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            opt = tmp / "synthetic.opt"
            opt.write_bytes(b"x")
            with (
                mock.patch.object(revo, "urlopen", _no_network),
                mock.patch.object(revo, "extract_from_opt", return_value=_fake_cd()),
                mock.patch.object(
                    revo,
                    "resolve_patient_demographics",
                    return_value={"noel_id": "TEST0001", "patient_dob": "", "patient_name": "", "patient_sex": "O"},
                ),
                mock.patch.object(revo, "resolve_study_uid", return_value="1.2.3"),
                mock.patch("transducin.sr_builder.build_sr", _fake_build_sr),
                mock.patch.object(revo, "_upload_to_orthanc", return_value=upload_ok),
                mock.patch.object(revo, "_move_to_processed") as move,
            ):
                ok = revo.process_opt(opt, tmp / "out", do_upload=True, do_move=True, wait_for_segmentation=False)
            return ok, move

    def test_upload_failure_keeps_opt_pending(self):
        ok, move = self._run(upload_ok=False)
        self.assertFalse(ok)
        move.assert_not_called()

    def test_upload_success_moves_opt(self):
        ok, move = self._run(upload_ok=True)
        self.assertTrue(ok)
        move.assert_called_once()


if __name__ == "__main__":
    unittest.main()
