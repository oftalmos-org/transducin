# transducin/cli.py
# SPDX-License-Identifier: Apache-2.0
"""Command line entry point: ``transducin convert | watch``.

``convert`` is the local, one-shot path: it reads the export, writes DICOM to the output
folder and stops. Unlike the hot-folder watcher it never moves or changes the source file and
never opens a network connection, and it does not need a NOEL ID.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path

from transducin import __version__

# Formats ``convert`` handles one file at a time. Cirrus exams are read as a whole folder
# (measurements are spread over several files), so they only go through ``watch``.
_CONVERT_IDS = frozenset({"revo_opt", "spectralis", "topcon"})
_CIRRUS_IDS = frozenset({"cirrus_dcm", "cirrus_pdf"})


@dataclass
class ConvertResult:
    """What one source file produced."""

    source: Path
    images: list[Path] = field(default_factory=list)
    reports: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.images or self.reports)


def _new_folder(output_dir: Path, name: str) -> Path:
    """Create and return ``output_dir/name``, or ``name_2``, ``name_3``… if it exists: never overwrites."""
    n = 1
    while True:
        folder = output_dir / (name if n == 1 else f"{name}_{n}")
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            n += 1


def convert_file(path: Path, output_dir: Path, patient_id: str = "") -> ConvertResult:
    """Convert one ``.opt`` / ``.e2e`` / ``.fda`` / ``.fds`` file into its own subfolder of ``output_dir``.

    ``patient_id`` replaces the identifier found in the file or its name; with it, neither the
    birth date nor a NOEL alias is written.
    """
    from transducin.adapter_registry import find_adapter
    from transducin.sr_builder import build_sr
    from transducin.sr_reference import pick_reference

    result = ConvertResult(path)
    adapter = find_adapter(path)
    if adapter is None or adapter.adapter_id not in _CONVERT_IDS:
        result.errors.append("format not supported by 'convert'")
        return result

    try:
        exams = adapter.extract_all(path)
    except Exception as exc:
        result.errors.append(f"could not read the file: {exc}")
        return result
    for cd in exams:
        cd.patient_name = ""
        if patient_id:
            cd.noel_id = ""
            cd.device_patient_id = patient_id
            cd.patient_dob = ""

    folder = _new_folder(output_dir, re.sub(r"\s+", "_", path.stem))
    try:
        result.images = [Path(p) for p in adapter.to_dicom(path, exams[0], folder) or []]
    except Exception as exc:
        result.errors.append(f"images: {exc}")

    for n, cd in enumerate(exams, 1):
        if not cd.has_measurements():
            continue
        suffix = "" if len(exams) == 1 else f"_{n}_{cd.laterality or 'X'}"
        dest = folder / f"{folder.name}_SR{suffix}.dcm"
        try:
            reference = pick_reference(result.images, cd.laterality or "", cd.study_type or "")
            build_sr(cd, reference_dataset=reference, output_path=dest)
            result.reports.append(dest)
        except Exception as exc:
            result.errors.append(f"measurements: {exc}")

    if not result.images and not result.reports:
        if not result.errors:
            if any(note.startswith("UNIDENTIFIED") for cd in exams for note in cd.confidence_notes):
                result.errors.append("the layer lines in this file cannot be identified yet, so nothing was measured")
            else:
                result.errors.append("no images or measurements found in the file")
        if not any(folder.iterdir()):
            folder.rmdir()
    return result


def _collect(inputs: list[str], output_dir: Path) -> tuple[list[Path], int, list[str]]:
    """Files to convert, number of Cirrus files skipped, and inputs that cannot be used."""
    from transducin.adapter_registry import find_adapter

    files: list[Path] = []
    cirrus = 0
    bad: list[str] = []
    for raw in inputs:
        path = Path(raw).expanduser().resolve()
        if path.is_file():
            candidates = [path]
        elif path.is_dir():
            candidates = sorted(p for p in path.rglob("*") if p.is_file() and output_dir not in p.parents)
        else:
            bad.append(f"{raw}: not found")
            continue
        for p in candidates:
            adapter = find_adapter(p)
            if adapter is not None and adapter.adapter_id in _CONVERT_IDS:
                if p not in files:
                    files.append(p)
            elif adapter is not None and adapter.adapter_id in _CIRRUS_IDS:
                cirrus += 1
            elif path.is_file():
                bad.append(f"{raw}: format not supported")
    return files, cirrus, bad


def _convert(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR, format="%(levelname)s %(message)s")
    if not args.verbose:
        import pydicom  # noqa: F401 — sets its own logger level on import, so it has to come first

        logging.getLogger("pydicom").setLevel(logging.ERROR)
        warnings.simplefilter("ignore")
    output_dir = Path(args.output).expanduser().resolve()
    files, cirrus, bad = _collect(args.inputs, output_dir)
    for message in bad:
        print(f"ERROR  {message}", file=sys.stderr)
    if cirrus:
        print(
            f"Skipped {cirrus} .dcm/.pdf file(s): Cirrus exams are converted per folder with 'transducin watch'.",
            file=sys.stderr,
        )
    failed = len(bad)
    for path in files:
        result = convert_file(path, output_dir, args.patient_id)
        status = "OK   " if result.ok else "ERROR"
        print(f"{status}  {path.name}: {len(result.images)} image(s), {len(result.reports)} report(s)")
        for error in result.errors:
            print(f"       {error}", file=sys.stderr)
        for written in result.images + result.reports:
            print(f"       {written}")
        failed += not result.ok
    if not files:
        print("Nothing to convert.", file=sys.stderr)
        return 1
    print("Output may still identify the patient (IDs, dates, file names). It is not anonymised.")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if argv[:1] == ["watch"]:  # keeps the watcher's own options
        from transducin.hot_folder_watcher import main as watch_main

        previous = sys.argv
        sys.argv = ["transducin watch", *argv[1:]]
        try:
            watch_main()
        finally:
            sys.argv = previous
        return 0

    parser = argparse.ArgumentParser(
        prog="transducin", description="Convert OCT exports to DICOM. Research use only; not a medical device."
    )
    parser.add_argument("--version", action="version", version=f"transducin {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    convert = commands.add_parser(
        "convert", help="convert .opt, .e2e, .fda and .fds files on this computer; sources are not modified"
    )
    convert.add_argument("inputs", nargs="+", metavar="PATH", help="file or folder (searched recursively)")
    convert.add_argument("-o", "--output", required=True, help="output folder")
    convert.add_argument("--patient-id", default="", help="write this PatientID instead of the one in the file")
    convert.add_argument("-v", "--verbose", action="store_true", help="show the reader's messages")
    commands.add_parser("watch", help="watch folders, convert new exports and send them to a PACS")
    return _convert(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
