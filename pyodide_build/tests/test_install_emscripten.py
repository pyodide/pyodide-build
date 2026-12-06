"""Tests for install_emscripten functionality"""

import shutil
import subprocess
from unittest.mock import MagicMock, call

import pytest

from pyodide_build.xbuildenv import CrossBuildEnvManager


def test_clone_emscripten_no_active_xbuildenv(tmp_path):
    """Test that _clone_emscripten raises error when no xbuildenv is active"""
    manager = CrossBuildEnvManager(tmp_path)

    with pytest.raises(
        ValueError,
        match="No active xbuildenv. Run `pyodide xbuildenv install` first.",
    ):
        manager._clone_emscripten()


def test_clone_emscripten_fresh_clone(tmp_path, monkeypatch):
    """Test cloning emsdk for the first time"""
    manager = CrossBuildEnvManager(tmp_path)

    # Setup: create active xbuildenv
    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")

    emsdk_dir = version_dir / "emsdk"

    # Mock subprocess.run to avoid actual git clone
    mock_run = MagicMock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", mock_run)

    # Execute
    result = manager._clone_emscripten()

    # Verify
    assert result == emsdk_dir
    mock_run.assert_called_once_with(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "https://github.com/emscripten-core/emsdk.git",
            str(emsdk_dir),
        ],
        check=True,
    )


def test_clone_emscripten_already_exists(tmp_path, monkeypatch):
    """Test that _clone_emscripten removes existing dir and clones fresh"""
    manager = CrossBuildEnvManager(tmp_path)

    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    emsdk_dir = version_dir / "emsdk"
    emsdk_dir.mkdir()
    manager.use_version("0.28.0")

    mock_run = MagicMock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", mock_run)

    result = manager._clone_emscripten()

    assert result == emsdk_dir
    assert not emsdk_dir.exists()
    mock_run.assert_called_once_with(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "https://github.com/emscripten-core/emsdk.git",
            str(emsdk_dir),
        ],
        check=True,
    )


def test_install_emscripten_no_active_xbuildenv(tmp_path):
    """Test that install_emscripten raises error when no xbuildenv is active"""
    manager = CrossBuildEnvManager(tmp_path)

    with pytest.raises(
        ValueError,
        match="No active xbuildenv. Run `pyodide xbuildenv install` first.",
    ):
        manager.install_emscripten()


def test_install_emscripten_fresh_install(tmp_path, monkeypatch):
    """Test installing Emscripten SDK for the first time"""
    manager = CrossBuildEnvManager(tmp_path)

    # Setup: create active xbuildenv
    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")

    patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
    patches_dir.mkdir(parents=True)
    patch_path = patches_dir / "test.patch"
    patch_path.touch()

    emsdk_dir = version_dir / "emsdk"
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"

    # Mock subprocess.run to track all calls
    def mock_run_side_effect(cmd, **kwargs):
        # Create upstream/emscripten directory after clone
        if isinstance(cmd, list) and "clone" in cmd:
            upstream_emscripten.mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess([], 0)

    mock_run = MagicMock(side_effect=mock_run_side_effect)
    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", mock_which)

    # Execute with default version
    result = manager.install_emscripten()

    # Verify
    assert result == emsdk_dir
    assert mock_run.call_count == 4  # clone + install + git apply + activate
    assert mock_which.call_count == 1  # install

    # Check the four subprocess calls
    calls = mock_run.call_args_list

    # 1. Clone emsdk
    assert calls[0] == call(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "https://github.com/emscripten-core/emsdk.git",
            str(emsdk_dir),
        ],
        check=True,
    )

    # 2. Install emsdk
    assert calls[1] == call(
        ["./emsdk", "install", "--build=Release", "latest"],
        cwd=emsdk_dir,
        check=True,
    )

    # 3. Apply patches (before activate)
    patch_cmd = calls[2][0][0]
    assert patch_cmd[:3] == ["git", "apply", "--verbose"]
    assert str(patch_path) in patch_cmd
    assert calls[2][1]["check"] is True
    assert calls[2][1]["cwd"] == upstream_emscripten
    assert calls[2][1]["env"]["GIT_DIR"] == "."

    # 4. Activate emsdk
    assert calls[3] == call(
        ["./emsdk", "activate", "--embedded", "--build=Release", "latest"],
        cwd=emsdk_dir,
        check=True,
    )


def test_install_emscripten_specific_version(tmp_path, monkeypatch):
    """Test installing a specific Emscripten SDK version"""
    manager = CrossBuildEnvManager(tmp_path)

    # Setup: create active xbuildenv
    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")
    patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
    patches_dir.mkdir(parents=True)
    patch_path = patches_dir / "test.patch"
    patch_path.touch()

    emsdk_dir = version_dir / "emsdk"
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"

    # Mock subprocess.run
    def mock_run_side_effect(cmd, **kwargs):
        # Create upstream/emscripten directory after clone
        if isinstance(cmd, list) and "clone" in cmd:
            upstream_emscripten.mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess([], 0)

    mock_run = MagicMock(side_effect=mock_run_side_effect)
    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", mock_which)

    # Execute with specific version
    emscripten_version = "3.1.46"
    result = manager.install_emscripten(emscripten_version)

    # Verify
    assert result == emsdk_dir
    assert mock_run.call_count == 4  # clone + install + git apply + activate
    assert mock_which.call_count == 1  # install

    calls = mock_run.call_args_list

    # Verify version is passed correctly to install (call 1)
    assert calls[1] == call(
        ["./emsdk", "install", "--build=Release", emscripten_version],
        cwd=emsdk_dir,
        check=True,
    )
    # Verify patch command (call 2)
    patch_cmd = calls[2][0][0]
    assert patch_cmd[:3] == ["git", "apply", "--verbose"]
    assert calls[2][1]["env"]["GIT_DIR"] == "."
    # Verify version is passed correctly to activate (call 3)
    assert calls[3] == call(
        [
            "./emsdk",
            "activate",
            "--embedded",
            "--build=Release",
            emscripten_version,
        ],
        cwd=emsdk_dir,
        check=True,
    )


def test_install_emscripten_with_existing_emsdk(tmp_path, monkeypatch):
    """Test installing Emscripten removes existing emsdk and clones fresh"""
    manager = CrossBuildEnvManager(tmp_path)
    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    emsdk_dir = version_dir / "emsdk"
    emsdk_dir.mkdir()
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"
    patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
    patches_dir.mkdir(parents=True)
    patch_path = patches_dir / "test.patch"
    patch_path.touch()

    def mock_run_side_effect(cmd, **kwargs):
        if isinstance(cmd, list) and "clone" in cmd:
            upstream_emscripten.mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess([], 0)

    mock_run = MagicMock(side_effect=mock_run_side_effect)
    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", mock_which)
    manager.use_version("0.28.0")

    result = manager.install_emscripten()

    assert result == emsdk_dir
    assert mock_run.call_count == 4
    assert mock_which.call_count == 1  # install

    calls = mock_run.call_args_list

    assert calls[0] == call(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "https://github.com/emscripten-core/emsdk.git",
            str(emsdk_dir),
        ],
        check=True,
    )

    assert calls[1] == call(
        ["./emsdk", "install", "--build=Release", "latest"],
        cwd=emsdk_dir,
        check=True,
    )

    patch_cmd = calls[2][0][0]
    assert patch_cmd[:3] == ["git", "apply", "--verbose"]
    assert calls[2][1]["check"] is True
    assert calls[2][1]["cwd"] == upstream_emscripten
    assert calls[2][1]["env"]["GIT_DIR"] == "."

    assert calls[3] == call(
        ["./emsdk", "activate", "--embedded", "--build=Release", "latest"],
        cwd=emsdk_dir,
        check=True,
    )


def test_install_emscripten_skips_when_already_installed(tmp_path, monkeypatch):
    manager = CrossBuildEnvManager(tmp_path)

    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")

    emsdk_dir = version_dir / "emsdk"
    emsdk_dir.mkdir()

    marker = version_dir / ".emscripten-version"
    marker.write_text("3.1.46")

    mock_run = MagicMock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", mock_run)

    result = manager.install_emscripten("3.1.46")

    assert result == emsdk_dir
    mock_run.assert_not_called()


def test_install_emscripten_reinstalls_different_version(tmp_path, monkeypatch):
    manager = CrossBuildEnvManager(tmp_path)

    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")
    patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
    patches_dir.mkdir(parents=True)
    patch_path = patches_dir / "test.patch"
    patch_path.touch()

    emsdk_dir = version_dir / "emsdk"
    emsdk_dir.mkdir()
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"
    upstream_emscripten.mkdir(parents=True)

    marker = version_dir / ".emscripten-version"
    marker.write_text("3.1.45")

    mock_run = MagicMock(return_value=subprocess.CompletedProcess([], 0))
    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", mock_which)

    result = manager.install_emscripten("3.1.46")

    assert result == emsdk_dir
    assert mock_run.call_count == 4
    assert mock_which.call_count == 1  # install
    assert marker.read_text() == "3.1.46"


def test_install_emscripten_force_reinstalls_same_version(tmp_path, monkeypatch):
    manager = CrossBuildEnvManager(tmp_path)

    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")
    patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
    patches_dir.mkdir(parents=True)
    patch_path = patches_dir / "test.patch"
    patch_path.touch()

    emsdk_dir = version_dir / "emsdk"
    emsdk_dir.mkdir()
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"
    upstream_emscripten.mkdir(parents=True)

    marker = version_dir / ".emscripten-version"
    marker.write_text("3.1.46")

    mock_run = MagicMock(return_value=subprocess.CompletedProcess([], 0))
    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", mock_which)

    result = manager.install_emscripten("3.1.46", force=True)

    assert result == emsdk_dir
    assert mock_run.call_count == 4
    assert mock_which.call_count == 1  # install
    assert marker.read_text() == "3.1.46"


def test_install_emscripten_writes_marker_on_success(tmp_path, monkeypatch):
    manager = CrossBuildEnvManager(tmp_path)

    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")

    emsdk_dir = version_dir / "emsdk"
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"

    def mock_run_side_effect(cmd, **kwargs):
        if isinstance(cmd, list) and "clone" in cmd:
            upstream_emscripten.mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess([], 0)

    mock_run = MagicMock(side_effect=mock_run_side_effect)
    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", mock_which)

    manager.install_emscripten("3.1.46")

    assert mock_which.call_count == 1  # install
    marker = version_dir / ".emscripten-version"
    assert marker.exists()
    assert marker.read_text() == "3.1.46"


def test_install_emscripten_patch_fails(tmp_path, monkeypatch):
    """Test handling of patch application failure due to version mismatch"""
    manager = CrossBuildEnvManager(tmp_path)

    # Setup: create active xbuildenv
    version_dir = tmp_path / "0.28.0"
    version_dir.mkdir()
    manager.use_version("0.28.0")
    patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
    patches_dir.mkdir(parents=True)
    patch_path = patches_dir / "test.patch"
    patch_path.touch()

    emsdk_dir = version_dir / "emsdk"
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"

    emscripten_version = "3.1.46"

    # Mock subprocess.run to fail on patch command
    def mock_run_with_error(cmd, **kwargs):
        # Create upstream/emscripten directory after clone
        if isinstance(cmd, list) and "clone" in cmd:
            upstream_emscripten.mkdir(parents=True, exist_ok=True)
        # Fail on patch command (shell=True command with "patch" in it)
        if (
            kwargs.get("check")
            and isinstance(cmd, list)
            and cmd[:3] == ["git", "apply", "--verbose"]
        ):
            raise subprocess.CalledProcessError(1, cmd, stderr="Patch failed")
        return subprocess.CompletedProcess(cmd, 0)

    mock_which = MagicMock(return_value="./emsdk")
    monkeypatch.setattr(subprocess, "run", mock_run_with_error)
    monkeypatch.setattr(shutil, "which", mock_which)

    # Execute and verify proper error message is raised
    with pytest.raises(
        RuntimeError,
        match=r"Failed to apply Emscripten patches\. This may occur if the Emscripten version.*does not match",
    ):
        manager.install_emscripten(emscripten_version)


def test_install_emscripten_for_pyodide_root(tmp_path, monkeypatch):
    # Regression test for https://github.com/pyodide/pyodide-build/issues/453
    # A build that runs against an xbuildenv other than the
    # selected one (PYODIDE_ROOT set by cibuildwheel, for instance) must get
    # Emscripten installed into that xbuildenv, with that xbuildenv's patches.
    manager = CrossBuildEnvManager(tmp_path)

    selected_dir = tmp_path / "0.28.0"
    other_dir = tmp_path / "0.29.0"
    patch_paths = {}
    for version_dir in (selected_dir, other_dir):
        patches_dir = version_dir / "xbuildenv" / "pyodide-root" / "emsdk" / "patches"
        patches_dir.mkdir(parents=True)
        patch_paths[version_dir] = patches_dir / "test.patch"
        patch_paths[version_dir].touch()
    manager.use_version("0.28.0")

    emsdk_dir = other_dir / "emsdk"
    upstream_emscripten = emsdk_dir / "upstream" / "emscripten"

    def mock_run_side_effect(cmd, **kwargs):
        # Create upstream/emscripten directory after clone
        if isinstance(cmd, list) and "clone" in cmd:
            upstream_emscripten.mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess([], 0)

    mock_run = MagicMock(side_effect=mock_run_side_effect)
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", MagicMock(return_value="./emsdk"))

    result = manager.install_emscripten(
        "3.1.46", pyodide_root=other_dir / "xbuildenv" / "pyodide-root"
    )

    assert result == emsdk_dir
    assert mock_run.call_count == 4  # clone + install + git apply + activate
    calls = mock_run.call_args_list

    # Cloned into, and installed from, the given xbuildenv
    assert calls[0][0][0][-1] == str(emsdk_dir)
    assert calls[1][1]["cwd"] == emsdk_dir

    # Patched with the given xbuildenv's patches
    patch_cmd = calls[2][0][0]
    assert str(patch_paths[other_dir]) in patch_cmd
    assert str(patch_paths[selected_dir]) not in patch_cmd
    assert calls[2][1]["cwd"] == upstream_emscripten

    assert (other_dir / ".emscripten-version").read_text() == "3.1.46"

    # The selected xbuildenv is left alone
    assert manager.current_version == "0.28.0"
    assert not (selected_dir / "emsdk").exists()
    assert not (selected_dir / ".emscripten-version").exists()
