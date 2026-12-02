"""Measure a commercial editor's save pipeline through its supported project and plugin APIs."""

import hashlib
import json
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

BUILD = "4215"
RUNTIMES = {
    "linux": ("tar.xz", "c153f418d3ab26b90ecce8c02a82e4e961025ed7a65f7e25060a5457d43e88d9"),
    "win32": ("zip", "14f9d6190d5d118bd61a7067a6b00e27e6a82f5f42a94e675792ec7734e09aca"),
}
REFERENCE = ["alpha  \nbeta", "one\t \nnext  ", "clean\n"]
VARIANTS = {
    "defaults": None,
    "preserve": (False, False),
    "trim": (True, False),
    "newline": (False, True),
    "both": (True, True),
}


def runtime():
    if sys.platform not in RUNTIMES or platform.machine().lower() not in ("amd64", "x86_64"):
        raise ValueError("The Sublime save lab supports Windows and Linux x64.")
    extension, digest = RUNTIMES[sys.platform]
    name = f"sublime_text_build_{BUILD}_x64.{extension}"
    return {"name": name, "sha256": digest, "url": "https://download.sublimetext.com/" + name}


def status(library):
    spec = runtime()
    with library.connect() as db:
        ready = db.execute("SELECT 1 FROM artifacts WHERE id=?", (spec["sha256"],)).fetchone() is not None
    return {**spec, "ready": ready, "build": BUILD}


def download_runtime():
    spec = runtime()
    with urllib.request.urlopen(spec["url"], timeout=40) as response:
        data = response.read(64 * 1024 * 1024 + 1)
    if hashlib.sha256(data).hexdigest() != spec["sha256"]:
        raise ValueError("The vendor download did not match the tested build.")
    return data


def setup(library):
    return library.add(runtime()["name"], download_runtime())


def project(trim, newline):
    return {
        "folders": [{"path": "."}],
        "settings": {
            "trim_trailing_white_space_on_save": "all" if trim else "none",
            "trim_only_modified_white_space": False,
            "ensure_newline_at_eof_on_save": newline,
        },
    }


def expected(text, trim, newline):
    if trim:
        text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    if newline and text and not text.endswith("\n"):
        text += "\n"
    return text


def prepare(directory, archive):
    if sys.platform == "win32":
        with zipfile.ZipFile(BytesIO(archive)) as bundle:
            bundle.extractall(directory)
        executable = directory / "sublime_text.exe"
    else:
        with tarfile.open(fileobj=BytesIO(archive), mode="r:xz") as bundle:
            bundle.extractall(directory, filter="data")
        executable = directory / "sublime_text" / "sublime_text"
    data = executable.parent / "Data"
    packages = data / "Packages"
    driver = packages / "BeeDazzleTrial"
    driver.mkdir(parents=True)
    # The archive digest pins the runtime and all packages loaded by the disposable instance.
    (driver / ".python-version").write_text("3.14")
    (driver / "trial.py").write_bytes((Path(__file__).parent / "assets/sublime_driver.txt").read_bytes())
    prefs = packages / "User" / "Preferences.sublime-settings"
    prefs.parent.mkdir()
    prefs.write_text(
        json.dumps(
            {
                "hot_exit": False,
                "update_check": False,
                "remember_open_files": False,
                "default_line_ending": "unix",
                "index_files": False,
                "ignored_packages": ["Vintage"],
            }
        )
    )
    trial = data / "BeeDazzleTrial"
    trial.mkdir()
    return executable, trial


def collect(archive, cases, replay=None):
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        raise ValueError("Start the agent in a graphical session or under Xvfb to run Sublime Text.")
    with tempfile.TemporaryDirectory(prefix="beedazzle-save-") as folder:
        directory = Path(folder)
        exe, trial = prepare(directory, archive)
        args = [str(exe), "--multiinstance", "--new-window"]
        if replay is not None:
            project_file = trial / "verified.sublime-project"
            project_file.write_bytes(replay)
            args.extend(["--project", str(project_file)])
        (trial / "plan.json").write_text(
            json.dumps({"cases": cases, "replay": replay is not None}), encoding="utf-8"
        )
        env = dict(os.environ)
        if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
            if "LD_LIBRARY_PATH_ORIG" in env:
                env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
            else:
                env.pop("LD_LIBRARY_PATH", None)
        # A fresh portable Data directory plus a separate editor instance keeps user packages out of the run.
        with subprocess.Popen(
            args,
            cwd=directory,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            children = set()
            if sys.platform == "win32":
                import psutil

                editor_process = psutil.Process(proc.pid)
            try:
                deadline = time.monotonic() + 85
                while not (trial / "done").exists():
                    if sys.platform == "win32" and proc.poll() is None:
                        try:
                            children.update(editor_process.children(recursive=True))
                        except psutil.NoSuchProcess:
                            pass
                    if (trial / "error").exists():
                        raise RuntimeError(
                            "The editor reported a failure: " + (trial / "error").read_text()[-700:]
                        )
                    if proc.poll() is not None or time.monotonic() > deadline:
                        phase = "project replay" if replay else "settings experiment"
                        count = len(list(trial.glob("[0-9][0-9][0-9].txt")))
                        raise ValueError(
                            f"Sublime Text stopped during the {phase} after {count}/{len(cases)} saves. "
                            "Check that the graphical session is available."
                        )
                    time.sleep(0.1)
                if (trial / "done").read_text() != BUILD:
                    raise ValueError("The trial ran on an unexpected editor build.")
                return [(trial / f"{i:03}.txt").read_bytes() for i in range(len(cases))]
            finally:
                try:
                    proc.wait(timeout=3 if (trial / "done").exists() else 0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                if sys.platform == "win32":
                    # The vendor crash reporter can outlive its parent and keep the portable folder locked.
                    # Only dispose descendants from this trial's extracted installation.
                    _, live = psutil.wait_procs(children, timeout=1)
                    for child in live:
                        try:
                            if Path(child.exe()).parent.samefile(exe.parent):
                                child.terminate()
                        except (psutil.NoSuchProcess, FileNotFoundError):
                            pass
                    psutil.wait_procs(live, timeout=4)


def experiment(library, trim, newline, samples=()):
    spec = runtime()
    try:
        archive = library.get(spec["sha256"])["data"]
    except ValueError as exc:
        raise ValueError(
            "Choose Save behavior lab → Get test editor, or import the official "
            f"{spec['name']} in BeeDazzle Desktop."
        ) from exc
    if hashlib.sha256(archive).hexdigest() != spec["sha256"]:
        raise ValueError("The stored runtime failed its integrity check.")
    if len(samples) > 4 or any(
        not s or len(s) > 2048 or any(not c.isprintable() and c not in "\t\n" for c in s) for s in samples
    ):
        raise ValueError(
            "Supply up to four nonempty plain-text samples of 1–2048 characters with LF endings."
        )
    inputs = [*REFERENCE, *samples]
    selected = project(trim, newline)
    experiments = {
        name: project(*flags) if flags else {"folders": [], "settings": {}}
        for name, flags in VARIANTS.items()
    }
    cases = [{"project": config, "input": text} for config in experiments.values() for text in inputs]
    output = iter(collect(archive, cases))
    observations = {name: [next(output).decode("utf-8") for _ in inputs] for name in experiments}
    project_bytes = json.dumps(selected, indent=2).encode() + b"\n"
    replay_cases = [{"input": text} for text in inputs]
    observations["replay"] = [raw.decode("utf-8") for raw in collect(archive, replay_cases, project_bytes)]
    fits = [
        name
        for name, flags in VARIANTS.items()
        if flags and observations["defaults"] == [expected(s, *flags) for s in inputs]
    ]
    requested = [expected(s, trim, newline) for s in inputs]
    matched_variant = next(name for name, flags in VARIANTS.items() if flags == (trim, newline))
    verified = observations["replay"] == requested == observations[matched_variant]
    report = {
        "editor": "Sublime Text",
        "build": BUILD,
        "runtime_sha256": spec["sha256"],
        "verified": verified,
        "default_rules_matching_observations": fits,
        "requested_profile": matched_variant,
        "saves_observed": len(cases) + len(replay_cases),
        "replay": "new editor instance opened exported project",
        "effects": {
            "trim_changed_samples": [
                i for i in range(len(inputs)) if observations["trim"][i] != observations["preserve"][i]
            ],
            "newline_changed_samples": [
                i for i in range(len(inputs)) if observations["newline"][i] != observations["preserve"][i]
            ],
        },
        "inputs": inputs,
        "outputs": observations,
    }
    result = {
        "report": report,
        "evidence": library.add("save-observations.json", json.dumps(report, indent=2).encode() + b"\n"),
    }
    if verified:
        result["project"] = library.add(f"beedazzle-{matched_variant}.sublime-project", project_bytes)
    return result
