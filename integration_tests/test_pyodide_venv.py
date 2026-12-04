"""
End-to-end smoke test for ``pyodide venv``.

Creates a Pyodide virtual environment, installs attrs with its test
dependencies, and runs the attrs test suite inside Pyodide.

The test uses whichever Pyodide distribution ``pyodide venv`` resolves: an
installed xbuildenv by default, or a Pyodide source checkout when
``PYODIDE_ROOT`` is set. The Pyodide repository runs this file from its
``pyodide-build`` submodule against its freshly built ``dist``.

This file lives outside ``pyodide_build/`` so the regular test runs do not
collect it. Run it explicitly with::

    pytest integration_tests/test_pyodide_venv.py
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ATTRS_VERSION = "25.3.0"

IS_WIN = sys.platform == "win32"


def run(cmd: list[str | Path], **kwargs) -> None:
    cmd = [str(c) for c in cmd]
    print("+", subprocess.list2cmdline(cmd), flush=True)
    subprocess.run(cmd, check=True, **kwargs)


def find_pyodide_cli() -> str:
    # Prefer the CLI installed next to the running interpreter, so the test
    # uses the pyodide-build under test even when PATH has another one.
    scripts_dir = Path(sys.executable).parent
    cli = shutil.which("pyodide", path=scripts_dir) or shutil.which("pyodide")
    if cli is None:
        pytest.fail("pyodide CLI not found. Is pyodide-build installed?")
    return cli


def venv_bin(venv: Path) -> Path:
    return venv / ("Scripts" if IS_WIN else "bin")


def activated_env(venv: Path) -> dict[str, str]:
    """Environment variables equivalent to sourcing the venv's activate script.

    On Windows the Pyodide CLI uses VIRTUAL_ENV to find site-packages, so this
    matters beyond PATH lookup.
    """
    env = os.environ.copy()
    env["VIRTUAL_ENV"] = str(venv)
    env["PATH"] = os.pathsep.join([str(venv_bin(venv)), env.get("PATH", "")])
    env.pop("PYTHONHOME", None)
    return env


def venv_command(venv: Path, name: str) -> str:
    """Resolve a command in the venv the way the shell would after activation."""
    cmd = shutil.which(name, path=str(venv_bin(venv)))
    assert cmd is not None, f"{name} not found in {venv_bin(venv)}"
    return cmd


@pytest.fixture
def workdir(tmp_path):
    # The space in the name is deliberate, as it tests venv paths that need
    # quoting.
    path = tmp_path / "test cmdline runner"
    path.mkdir()
    return path


@pytest.fixture
def pyodide_venv(workdir):
    venv = workdir / ".venv-pyodide"
    run([find_pyodide_cli(), "venv", venv], cwd=workdir)
    return venv


def test_attrs_test_suite(pyodide_venv, workdir):
    env = activated_env(pyodide_venv)
    python = venv_command(pyodide_venv, "python")
    pip = venv_command(pyodide_venv, "pip")

    run(
        [
            "git",
            "clone",
            "https://github.com/python-attrs/attrs",
            "--depth",
            "1",
            "--branch",
            ATTRS_VERSION,
        ],
        cwd=workdir,
    )
    attrs_dir = workdir / "attrs"

    run([pip, "install", ".[tests]"], cwd=attrs_dir, env=env)
    # mypy_plugins uses pty and stuff that isn't supported on Emscripten.
    run([pip, "uninstall", "pytest-mypy-plugins", "-y"], cwd=attrs_dir, env=env)
    run([python, "-m", "pytest", "-k", "not mypy"], cwd=attrs_dir, env=env)
