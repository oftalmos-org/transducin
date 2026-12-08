# transducin/alerts.py
#
# Avisos operativos y latidos de los watchers.
#
# REGLA: un aviso nunca lleva datos de pacientes. Solo el servicio, el tipo de
# fallo y conteos. Quien llama no debe pasar nombres, IDs ni nombres de archivo.
#
# Canales (todos opcionales, el fallo de uno no afecta a los demás):
#   - Correo SMTP con STARTTLS, si están SMTP_HOST y ALERT_EMAIL_TO en el .env.
#   - Registro de eventos de Windows (Aplicación, origen "Transducin").
#   - Notificación emergente de Windows (solo se ve desde una sesión de usuario,
#     por eso la usa el monitor y no los servicios).
#
# Variables de entorno:
#   SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASS, ALERT_EMAIL_TO,
#   ALERT_EMAIL_FROM (por defecto SMTP_USER)
#   ALERT_THROTTLE_MINUTES (60)   un aviso por tipo como máximo en ese tiempo
#   ALERT_STATE_DIR (logs)        dónde se guardan el estado y los latidos

from __future__ import annotations

import json
import logging
import os
import smtplib
import socket
import subprocess
import sys
import time
from email.message import EmailMessage
from pathlib import Path

logger = logging.getLogger("transducin.alerts")

_TOAST_APP_ID = (
    r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
    r"\WindowsPowerShell\v1.0\powershell.exe"
)

_TOAST_SCRIPT = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
    "ContentType = WindowsRuntime] > $null; "
    "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
    "$t = $x.GetElementsByTagName('text'); "
    "$t.Item(0).AppendChild($x.CreateTextNode($env:TRANSDUCIN_TOAST_TITLE)) > $null; "
    "$t.Item(1).AppendChild($x.CreateTextNode($env:TRANSDUCIN_TOAST_BODY)) > $null; "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "$env:TRANSDUCIN_TOAST_APP).Show("
    "[Windows.UI.Notifications.ToastNotification]::new($x))"
)


def _state_dir() -> Path:
    return Path(os.environ.get("ALERT_STATE_DIR", "logs"))


def _throttle_seconds() -> int:
    return int(os.environ.get("ALERT_THROTTLE_MINUTES", "60")) * 60


# ── Latidos ──────────────────────────────────────────────────────────────────


def heartbeat_path(name: str, state_dir: Path | None = None) -> Path:
    return (state_dir or _state_dir()) / f"heartbeat_{name}.txt"


def write_heartbeat(name: str, state_dir: Path | None = None) -> None:
    """Deja constancia de que el servicio `name` sigue vivo. Nunca lanza."""
    try:
        p = heartbeat_path(name, state_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="ascii")
    except Exception as e:  # un latido fallido no debe tumbar el watcher
        logger.debug("No se pudo escribir el latido %s: %s", name, e)


def heartbeat_age_seconds(name: str, state_dir: Path | None = None, now: float | None = None) -> float | None:
    """Segundos desde el último latido, o None si no hay latido."""
    p = heartbeat_path(name, state_dir)
    try:
        return (now if now is not None else time.time()) - p.stat().st_mtime
    except OSError:
        return None


# ── Anti-spam ────────────────────────────────────────────────────────────────


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _should_send(kind: str, state_dir: Path, now: float) -> bool:
    path = state_dir / "alert_state.json"
    state = _load_state(path)
    last = float(state.get(kind, 0))
    if now - last < _throttle_seconds():
        return False
    state[kind] = now
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    except Exception as e:
        logger.debug("No se pudo guardar el estado de avisos: %s", e)
    return True


# ── Canales ──────────────────────────────────────────────────────────────────


def _send_email(subject: str, body: str) -> bool:
    host = os.environ.get("SMTP_HOST", "")
    to = os.environ.get("ALERT_EMAIL_TO", "")
    if not host or not to:
        return False
    user = os.environ.get("SMTP_USER", "")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("ALERT_EMAIL_FROM", user)
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls()
        if user:
            s.login(user, os.environ.get("SMTP_PASS", ""))
        s.send_message(msg)
    return True


def _windows_event(subject: str, body: str) -> bool:
    if sys.platform != "win32":
        return False
    r = subprocess.run(
        [
            "eventcreate",
            "/L",
            "APPLICATION",
            "/T",
            "WARNING",
            "/SO",
            "Transducin",
            "/ID",
            "100",
            "/D",
            f"{subject}. {body}"[:1000],
        ],
        capture_output=True,
        timeout=15,
        check=False,
    )
    return r.returncode == 0


def _windows_toast(subject: str, body: str) -> bool:
    if sys.platform != "win32":
        return False
    env = dict(
        os.environ, TRANSDUCIN_TOAST_TITLE=subject, TRANSDUCIN_TOAST_BODY=body, TRANSDUCIN_TOAST_APP=_TOAST_APP_ID
    )
    r = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT],
        env=env,
        capture_output=True,
        timeout=20,
        check=False,
    )
    return r.returncode == 0


# ── API ──────────────────────────────────────────────────────────────────────


def send_alert(
    kind: str,
    subject: str,
    body: str,
    *,
    toast: bool = False,
    state_dir: Path | None = None,
    now: float | None = None,
) -> bool:
    """Envía un aviso por los canales configurados.

    kind    Tipo de aviso; se manda uno por tipo como máximo cada
            ALERT_THROTTLE_MINUTES.
    subject, body  Texto SIN datos de pacientes: servicio, fallo y conteos.
    toast   Mostrar además una notificación emergente (sesión de usuario).

    Devuelve True si se envió (no estaba limitado por el anti-spam). Nunca lanza.
    """
    try:
        if not _should_send(kind, state_dir or _state_dir(), now if now is not None else time.time()):
            return False
        subject = f"[Transducin {socket.gethostname()}] {subject}"
        logger.warning("AVISO %s: %s | %s", kind, subject, body)
        channels = [("correo", _send_email), ("evento", _windows_event)]
        if toast:
            channels.append(("emergente", _windows_toast))
        for name, fn in channels:
            try:
                fn(subject, body)
            except Exception as e:
                logger.error("Aviso por %s falló: %s", name, type(e).__name__)
        return True
    except Exception as e:
        logger.error("send_alert falló: %s", type(e).__name__)
        return False
