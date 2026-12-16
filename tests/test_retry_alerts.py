"""
tests/test_retry_alerts.py — reintento del Revo, avisos y monitor.

Sin PHI y sin red: no se abre ninguna conexión ni se manda ningún aviso real.
Compatible con pytest y con `python -m unittest`.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import transducin.pts925_watcher as pts
import transducin.revo_watcher as revo
from transducin import alerts, monitor

OLD = time.time() - 3600  # exportado hace una hora


def _mk_opt(folder: Path, name: str, mtime: float = OLD) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_bytes(b"x")
    os.utime(f, (mtime, mtime))
    return f


class RetryPendingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [
            mock.patch.object(revo, "write_heartbeat"),
            mock.patch.object(revo, "send_alert"),
            mock.patch.object(revo, "RETRY_SINCE", ""),
            mock.patch.object(revo, "RETRY_MAX", 3),
            mock.patch.object(revo, "RETRY_MIN_AGE", 300),
        ]
        self.hb, self.alert = self.patches[0].start(), self.patches[1].start()
        for p in self.patches[2:]:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def test_candidates_skip_processed_recent_busy_and_old(self):
        a = _mk_opt(self.tmp, "a.opt")
        _mk_opt(self.tmp / "processed", "b.opt")
        _mk_opt(self.tmp, "recent.opt", mtime=time.time())
        busy = _mk_opt(self.tmp, "busy.opt")
        _mk_opt(self.tmp, "antiguo.opt", mtime=time.time() - 400 * 86400)
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
        with mock.patch.object(revo, "RETRY_SINCE", since):
            got = revo.find_retry_candidates(self.tmp, {}, busy={str(busy)})
        self.assertEqual(got, [a])

    def test_success_clears_attempts_and_does_not_alert(self):
        f = _mk_opt(self.tmp, "a.opt")
        attempts = {str(f): 1}
        with mock.patch.object(revo, "process_opt", return_value=True) as proc:
            counts = revo.retry_pending(self.tmp, self.tmp / "out", attempts)
        self.assertEqual(counts, {"ok": 1, "failed": 0, "exhausted": 0})
        self.assertEqual(attempts, {})
        self.assertFalse(proc.call_args.kwargs["wait_for_segmentation"])
        self.alert.assert_not_called()

    def test_failures_stop_at_max_and_alert_without_filenames(self):
        f = _mk_opt(self.tmp, "PACIENTE_SECRETO.opt")
        attempts: dict = {}
        with mock.patch.object(revo, "process_opt", return_value=False) as proc:
            for _ in range(6):
                revo.retry_pending(self.tmp, self.tmp / "out", attempts)
        self.assertEqual(proc.call_count, 3)  # RETRY_MAX
        self.assertEqual(attempts[str(f)], 3)
        kinds = [c.args[0] for c in self.alert.call_args_list]
        self.assertEqual(kinds, ["revo_retry_failed", "revo_retry_failed", "revo_retry_exhausted"])
        for c in self.alert.call_args_list:
            self.assertNotIn("PACIENTE_SECRETO", " ".join(c.args))

    def test_exception_counts_as_failure(self):
        _mk_opt(self.tmp, "a.opt")
        with mock.patch.object(revo, "process_opt", side_effect=RuntimeError("boom")):
            counts = revo.retry_pending(self.tmp, self.tmp / "out", {})
        self.assertEqual(counts["failed"], 1)


class AlertsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _send(self, now, **env):
        base = {"SMTP_HOST": "", "ALERT_EMAIL_TO": "", "ALERT_THROTTLE_MINUTES": "60"}
        with (
            mock.patch.dict(os.environ, {**base, **env}),
            mock.patch.object(alerts, "_windows_event") as ev,
            mock.patch.object(alerts, "_windows_toast") as toast,
            mock.patch.object(alerts.smtplib, "SMTP") as smtp,
        ):
            sent = alerts.send_alert("k", "asunto", "cuerpo", state_dir=self.tmp, now=now)
        return sent, ev, toast, smtp

    def test_throttle_one_per_kind_per_hour(self):
        self.assertTrue(self._send(1.0e9)[0])
        self.assertFalse(self._send(1.0e9 + 59 * 60)[0])
        self.assertTrue(self._send(1.0e9 + 61 * 60)[0])

    def test_email_only_when_configured(self):
        _, ev, toast, smtp = self._send(1.0e6)
        smtp.assert_not_called()
        ev.assert_called_once()
        toast.assert_not_called()
        _, _, _, smtp = self._send(
            2.0e6, SMTP_HOST="smtp.test", ALERT_EMAIL_TO="a@test", SMTP_USER="u@test", SMTP_PASS="p"
        )
        smtp.assert_called_once()
        server = smtp.return_value.__enter__.return_value
        server.starttls.assert_called_once()
        msg = server.send_message.call_args.args[0]
        self.assertIn("asunto", msg["Subject"])

    def test_channel_failure_never_raises(self):
        with (
            mock.patch.dict(os.environ, {"SMTP_HOST": "smtp.test", "ALERT_EMAIL_TO": "a@test"}),
            mock.patch.object(alerts, "_windows_event", side_effect=OSError),
            mock.patch.object(alerts.smtplib, "SMTP", side_effect=OSError),
        ):
            self.assertTrue(alerts.send_alert("k2", "s", "b", state_dir=self.tmp, now=5.0e6))

    def test_heartbeat_age(self):
        self.assertIsNone(alerts.heartbeat_age_seconds("x", self.tmp))
        alerts.write_heartbeat("x", self.tmp)
        self.assertLess(alerts.heartbeat_age_seconds("x", self.tmp), 5)


class MonitorTests(unittest.TestCase):
    def _check(self, states, ages, watch=""):
        env = {
            "TRANSDUCIN_SERVICES": "SvcA,SvcB",
            "MONITOR_HEARTBEATS": "revo,pts925",
            "REVO_WATCH_FOLDER": watch,
            "REVO_RETRY_SINCE": "",
        }
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(monitor, "service_state", side_effect=lambda n: states[n]),
            mock.patch.object(monitor, "heartbeat_age_seconds", side_effect=lambda n, now=None: ages[n]),
        ):
            return [k for k, _, _ in monitor.check()]

    def test_all_good(self):
        self.assertEqual(self._check({"SvcA": "RUNNING", "SvcB": "RUNNING"}, {"revo": 20, "pts925": 40}), [])

    def test_stopped_service_and_stale_heartbeat(self):
        got = self._check({"SvcA": "STOPPED", "SvcB": "RUNNING"}, {"revo": 20, "pts925": 5000})
        self.assertEqual(got, ["service_SvcA", "heartbeat_pts925"])

    def test_missing_heartbeat_and_stale_pending(self):
        tmp = Path(tempfile.mkdtemp())
        _mk_opt(tmp, "a.opt")
        _mk_opt(tmp, "nuevo.opt", mtime=time.time())
        _mk_opt(tmp / "processed", "b.opt")
        got = self._check({"SvcA": "RUNNING", "SvcB": "RUNNING"}, {"revo": None, "pts925": 1}, watch=str(tmp))
        self.assertEqual(got, ["heartbeat_revo", "revo_pending"])


class PtsPollWatchTests(unittest.TestCase):
    def test_alert_after_consecutive_failed_polls(self):
        def failing_poll():
            pts._note_net_error()
            return 0

        with (
            mock.patch.object(pts, "write_heartbeat") as hb,
            mock.patch.object(pts, "send_alert") as alert,
            mock.patch.object(pts, "ALERT_AFTER_FAILED_POLLS", 3),
        ):
            n = 0
            with mock.patch.object(pts, "poll_once", failing_poll):
                for _ in range(2):
                    n = pts._poll_and_watch(n)
                alert.assert_not_called()
                n = pts._poll_and_watch(n)
                alert.assert_called_once()
            with mock.patch.object(pts, "poll_once", return_value=0):
                self.assertEqual(pts._poll_and_watch(n), 0)
            self.assertEqual(hb.call_count, 4)


class PtsSeriesGiveUpTests(unittest.TestCase):
    def test_unreadable_series_is_dropped_after_max_attempts(self):
        entries = [{"orthanc_series_id": "s1"}, {"orthanc_series_id": "s2"}]
        with (
            mock.patch.object(pts, "find_unpaired_opv_series", return_value=entries),
            mock.patch.object(
                pts, "process_unpaired_opv", side_effect=lambda e: e["orthanc_series_id"] == "s2"
            ) as proc,
            mock.patch.object(pts, "MAX_SERIES_ATTEMPTS", 2),
            mock.patch.dict(pts._series_failures, {}, clear=True),
        ):
            for _ in range(4):
                pts.poll_once()
            s1_calls = [c for c in proc.call_args_list if c.args[0]["orthanc_series_id"] == "s1"]
            self.assertEqual(len(s1_calls), 2)

    def test_network_failure_does_not_count_against_series(self):
        def net_fail(entry):
            pts._note_net_error()
            return False

        with (
            mock.patch.object(pts, "find_unpaired_opv_series", return_value=[{"orthanc_series_id": "s1"}]),
            mock.patch.object(pts, "process_unpaired_opv", side_effect=net_fail) as proc,
            mock.patch.object(pts, "MAX_SERIES_ATTEMPTS", 2),
            mock.patch.dict(pts._series_failures, {}, clear=True),
        ):
            for _ in range(4):
                pts.poll_once()
            self.assertEqual(proc.call_count, 4)


if __name__ == "__main__":
    unittest.main()
