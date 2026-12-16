# transducin/monitor.py
#
# Vigilante de los watchers. Lo lanza una tarea programada cada 5 minutos en la
# sesión del usuario (para que la notificación emergente se vea).
#
# Comprueba:
#   1. Que los servicios de Windows estén en ejecución.
#   2. Que el latido de cada watcher sea reciente.
#   3. Cuántos .opt del Revo siguen pendientes de subir.
#
# Si algo falla llama a alerts.send_alert (correo + evento + emergente). Los
# avisos solo llevan el nombre del servicio y conteos, nunca datos de pacientes.
#
# Variables de entorno (.env):
#   TRANSDUCIN_SERVICES            "TransducinRevoWatcher,TransducinPTSWatcher"
#   MONITOR_HEARTBEATS             "revo,pts925"
#   MONITOR_HEARTBEAT_MAX_AGE      600   (segundos)
#   MONITOR_PENDING_MAX_AGE        1800  (segundos que puede esperar un .opt)
#   REVO_WATCH_FOLDER, REVO_RETRY_SINCE
#
# Uso:
#   python -m transducin.monitor          # una comprobación; código 1 si hay problemas
#   python -m transducin.monitor --test   # manda un aviso de prueba por todos los canales

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from transducin.alerts import heartbeat_age_seconds, send_alert

logger = logging.getLogger("transducin.monitor")


def _csv_env(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


def service_state(name: str) -> str:
    """Estado del servicio de Windows: RUNNING, STOPPED, ... o MISSING."""
    try:
        r = subprocess.run(["sc", "query", name], capture_output=True, text=True, timeout=15, check=False)
    except Exception:
        return "UNKNOWN"
    if r.returncode != 0:
        return "MISSING"
    for line in r.stdout.splitlines():
        if "STATE" in line or "ESTADO" in line:
            return line.split()[-1].upper()
    return "UNKNOWN"


def count_stale_pending(watch_dir: Path, since_ts: float, max_age: float, now: float | None = None) -> int:
    """.opt fuera de processed/ que llevan más de `max_age` s esperando."""
    now = time.time() if now is None else now
    n = 0
    for f in watch_dir.rglob("*"):
        if f.suffix.lower() != ".opt" or "processed" in f.parts:
            continue
        try:
            mtime = f.stat().st_mtime
        except OSError:
            continue
        if mtime >= since_ts and now - mtime > max_age:
            n += 1
    return n


def check(now: float | None = None) -> list[tuple[str, str, str]]:
    """Devuelve la lista de problemas como (tipo, asunto, cuerpo)."""
    problems: list[tuple[str, str, str]] = []

    for svc in _csv_env("TRANSDUCIN_SERVICES", "TransducinRevoWatcher,TransducinPTSWatcher"):
        state = service_state(svc)
        if state != "RUNNING":
            problems.append(
                (
                    f"service_{svc}",
                    f"Servicio detenido: {svc}",
                    f"El servicio {svc} está en estado {state}. No se están subiendo estudios de ese equipo.",
                )
            )

    max_age = int(os.environ.get("MONITOR_HEARTBEAT_MAX_AGE", "600"))
    for hb in _csv_env("MONITOR_HEARTBEATS", "revo,pts925"):
        age = heartbeat_age_seconds(hb, now=now)
        if age is None or age > max_age:
            detalle = "no hay latido" if age is None else f"último latido hace {age / 60:.0f} min"
            problems.append(
                (
                    f"heartbeat_{hb}",
                    f"Watcher sin actividad: {hb}",
                    (
                        f"El watcher {hb} no da señales ({detalle}). "
                        "Puede estar colgado aunque el servicio figure en ejecución."
                    ),
                )
            )

    watch = os.environ.get("REVO_WATCH_FOLDER", "")
    if watch and Path(watch).exists():
        since = os.environ.get("REVO_RETRY_SINCE", "")
        try:
            since_ts = datetime.strptime(since, "%Y-%m-%d").timestamp() if since else 0.0
        except ValueError:
            since_ts = 0.0
        n = count_stale_pending(Path(watch), since_ts, int(os.environ.get("MONITOR_PENDING_MAX_AGE", "1800")), now=now)
        if n:
            problems.append(
                (
                    "revo_pending",
                    "Revo: estudios sin subir",
                    f"{n} archivo(s) .opt llevan más de 30 min sin subirse a Orthanc.",
                )
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Vigilante de los watchers de Transducin")
    parser.add_argument("--test", action="store_true", help="Enviar un aviso de prueba por todos los canales")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    if args.test:
        sent = send_alert(
            f"test_{int(time.time())}",
            "Aviso de prueba",
            "Si lees esto, los avisos de Transducin funcionan.",
            toast=True,
        )
        print("Aviso de prueba enviado." if sent else "No se pudo enviar el aviso de prueba.")
        return 0

    problems = check()
    for kind, subject, body in problems:
        send_alert(kind, subject, body, toast=True)
    if not problems:
        logger.info("Todo en orden.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
