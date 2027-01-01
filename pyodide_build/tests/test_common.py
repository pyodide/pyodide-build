import os
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest
import requests
from packaging.tags import Tag

from pyodide_build.common import (
    IS_WIN,
    DownloadError,
    _find_matching_wheels,
    check_wasm_magic_number,
    default_xbuildenv_path,
    environment_substitute_args,
    extract_wheel_metadata_file,
    find_matching_wheel,
    find_missing_executables,
    make_zip_archive,
    parse_top_level_import_name,
    raise_for_status,
    repack_zip_archive,
    xbuildenv_dirname,
)


@pytest.mark.parametrize(
    "pkg",
    [
        {
            "name": "pkg_singlefile-1.0.0-py3-none-any.whl",
            "file": "singlefile.py",
            "content": "pass\n",
            "top_level": ["singlefile"],
        },
        {
            "name": "pkg_flit-1.0.0-py3-none-any.whl",
            "file": "pkg_flit/__init__.py",
            "content": "pass\n",
            "top_level": ["pkg_flit"],
        },
    ],
)
def test_parse_top_level_import_name(pkg, tmp_path):
    with zipfile.ZipFile(tmp_path / pkg["name"], "w") as whlzip:
        whlzip.writestr(pkg["file"], data=pkg["content"])

    top_level = parse_top_level_import_name(tmp_path / pkg["name"])
    assert top_level == pkg["top_level"]


def test_find_missing_executables(monkeypatch):
    import shutil

    pkgs = ["a", "b", "c"]
    with monkeypatch.context() as m:
        m.setattr(shutil, "which", lambda exe: None)
        assert pkgs == find_missing_executables(pkgs)

    with monkeypatch.context() as m:
        m.setattr(shutil, "which", lambda exe: "/bin")
        assert [] == find_missing_executables(pkgs)


def test_environment_var_substitution(monkeypatch):
    monkeypatch.setenv("PYODIDE_BASE", "pyodide_build_dir")
    monkeypatch.setenv("BOB", "Robert Mc Roberts")
    monkeypatch.setenv("FRED", "Frederick F. Freddertson Esq.")
    monkeypatch.setenv("JIM", "James Ignatius Morrison:Jimmy")
    args = environment_substitute_args(
        {
            "ldflags": '"-l$(PYODIDE_BASE)"',
            "cxxflags": "$(BOB)",
            "cflags": "$(FRED)",
            "test_var": "$(BOB)$(UNDEFINED_VAR)",
        }
    )
    assert (
        args["cflags"] == "Frederick F. Freddertson Esq."
        and args["cxxflags"] == "Robert Mc Roberts"
        and args["ldflags"] == '"-lpyodide_build_dir"'
        # Emulate expanding undefined variables to empty strings.
        and args["test_var"] == "Robert Mc Roberts"
    )


@pytest.mark.parametrize(
    "compression_level, expected_compression_type",
    [(6, zipfile.ZIP_DEFLATED), (0, zipfile.ZIP_STORED)],
)
def test_make_zip_archive(tmp_path, compression_level, expected_compression_type):
    input_dir = tmp_path / "a"
    input_dir.mkdir()
    (input_dir / "b.txt").write_text(".")
    (input_dir / "c").mkdir()
    (input_dir / "c/d").write_bytes(b"")

    output_dir = tmp_path / "output.zip"

    make_zip_archive(output_dir, input_dir, compression_level=compression_level)

    with zipfile.ZipFile(output_dir) as fh:
        assert set(fh.namelist()) == {"b.txt", "c/", "c/d"}
        assert fh.read("b.txt") == b"."
        assert fh.getinfo("b.txt").compress_type == expected_compression_type


@pytest.mark.parametrize(
    "compression_level, expected_compression_type, expected_size",
    [(6, zipfile.ZIP_DEFLATED, 220), (0, zipfile.ZIP_STORED, 1207)],
)
def test_repack_zip_archive(
    tmp_path, compression_level, expected_compression_type, expected_size
):
    input_path = tmp_path / "archive.zip"

    data = "a" * 1000

    with zipfile.ZipFile(
        input_path, "w", compression=zipfile.ZIP_BZIP2, compresslevel=3
    ) as fh:
        fh.writestr("a/b.txt", data)
        fh.writestr("a/b/c.txt", "d")

    repack_zip_archive(input_path, compression_level=compression_level)

    with zipfile.ZipFile(input_path) as fh:
        assert fh.namelist() == ["a/b.txt", "a/b/c.txt"]
        assert fh.getinfo("a/b.txt").compress_type == expected_compression_type
    assert input_path.stat().st_size == expected_size


def test_extract_wheel_metadata_file(tmp_path):
    # Test extraction if metadata exists

    input_path = tmp_path / "pkg-0.1-abc.whl"
    metadata_path = "pkg-0.1.dist-info/METADATA"
    metadata_str = "This is METADATA"

    with zipfile.ZipFile(input_path, "w") as fh:
        fh.writestr(metadata_path, metadata_str)

    output_path = tmp_path / f"{input_path.name}.metadata"

    extract_wheel_metadata_file(input_path, output_path)
    assert output_path.read_text() == metadata_str

    # Test extraction if metadata is missing

    input_path_empty = tmp_path / "pkg-0.2-abc.whl"

    with zipfile.ZipFile(input_path_empty, "w") as fh:
        pass

    output_path_empty = tmp_path / f"{input_path_empty.name}.metadata"

    with pytest.raises(RuntimeError):
        extract_wheel_metadata_file(input_path_empty, output_path_empty)


def test_check_wasm_magic_number(tmp_path):
    wasm_magic_number = b"\x00asm\x01\x00\x00\x00\x00\x11"
    not_wasm_magic_number = b"\x7fELF\x02\x01\x01\x00\x00\x00"

    (tmp_path / "goodfile.so").write_bytes(wasm_magic_number)
    assert check_wasm_magic_number(tmp_path / "goodfile.so") is True

    (tmp_path / "badfile.so").write_bytes(not_wasm_magic_number)
    assert check_wasm_magic_number(tmp_path / "badfile.so") is False


def test_default_xbuildenv_path(tmp_path, reset_cache):
    import platformdirs

    dirname = xbuildenv_dirname()

    assert (
        default_xbuildenv_path()
        == Path(platformdirs.user_cache_dir("pyodide-build")) / dirname
    )


def test_xbuildenv_dirname_is_installation_scoped(tmp_path, monkeypatch):
    import sys

    first_prefix = tmp_path / "venv-1"
    second_prefix = tmp_path / "venv-2"

    monkeypatch.setattr(sys, "prefix", str(first_prefix))
    first_dirname = xbuildenv_dirname()

    monkeypatch.setattr(sys, "prefix", str(first_prefix))
    assert xbuildenv_dirname() == first_dirname

    monkeypatch.setattr(sys, "prefix", str(second_prefix))
    assert xbuildenv_dirname() != first_dirname


def test_default_xbuildenv_path_xdg_cache_home(tmp_path, reset_cache):
    import sys

    import platformdirs

    if sys.platform != "linux":
        pytest.skip("Test only runs on Linux")

    os.environ.pop("XDG_CACHE_HOME", None)

    dirname = xbuildenv_dirname()

    assert (
        default_xbuildenv_path()
        == Path(platformdirs.user_cache_dir("pyodide-build")) / dirname
    )

    reset_cache()

    os.environ["XDG_CACHE_HOME"] = str(tmp_path)

    assert default_xbuildenv_path() == tmp_path / "pyodide-build" / dirname

    reset_cache()

    not_writeable_path = tmp_path / "not_writeable"
    not_writeable_path.mkdir()
    not_writeable_path.chmod(0o444)

    os.environ["XDG_CACHE_HOME"] = str(not_writeable_path)

    assert default_xbuildenv_path() == Path.cwd() / dirname

    reset_cache()

    os.environ.pop("XDG_CACHE_HOME", None)


def test_default_xbuildenv_path_env_var(tmp_path, reset_cache, monkeypatch):
    from pathlib import Path

    # default case
    monkeypatch.delenv("PYODIDE_XBUILDENV_PATH", raising=False)

    import platformdirs

    dirname = xbuildenv_dirname()

    baseline_path = Path(platformdirs.user_cache_dir("pyodide-build")) / dirname

    assert default_xbuildenv_path() == baseline_path

    reset_cache()

    # custom path
    custom_path = tmp_path / "custom_xbuildenv_path"
    custom_path.mkdir(exist_ok=True)

    monkeypatch.setenv("PYODIDE_XBUILDENV_PATH", str(custom_path))

    assert default_xbuildenv_path() == custom_path.resolve()

    reset_cache()

    # relative path from cwd
    relative_dir = Path("../relative/xbuildenv").resolve()
    monkeypatch.setenv("PYODIDE_XBUILDENV_PATH", str(relative_dir))

    expected_path = Path.cwd() / relative_dir
    assert default_xbuildenv_path() == expected_path

    reset_cache()

    monkeypatch.setenv("PYODIDE_XBUILDENV_PATH", "")
    assert default_xbuildenv_path() == baseline_path


@pytest.mark.windows
def test_default_xbuildenv_path_env_var_non_writable(
    tmp_path, reset_cache, monkeypatch, request
):
    import platformdirs

    dirname = xbuildenv_dirname()
    baseline_path = Path(platformdirs.user_cache_dir("pyodide-build")) / dirname

    non_writable_path = tmp_path / "non_writable"
    non_writable_path.mkdir(exist_ok=True)

    # Remove write permissions
    if IS_WIN:
        # Windows ignores the read-only attribute on directories, so write
        # access has to be denied through the directory's ACL instead.
        username = os.environ["USERNAME"]
        subprocess.run(
            ["icacls", str(non_writable_path), "/deny", f"{username}:W"],
            check=True,
            capture_output=True,
        )
        request.addfinalizer(
            lambda: subprocess.run(
                ["icacls", str(non_writable_path), "/remove:d", username],
                check=True,
                capture_output=True,
            )
        )
    else:
        mode = stat.S_IMODE(non_writable_path.stat().st_mode)
        non_writable_path.chmod(mode & ~stat.S_IWRITE)
        request.addfinalizer(lambda: non_writable_path.chmod(mode))

    monkeypatch.setenv("PYODIDE_XBUILDENV_PATH", str(non_writable_path))

    assert default_xbuildenv_path() == baseline_path


# Bug 1: _find_matching_wheels should yield each wheel at most once even if its
# compressed tag set matches multiple entries in supported_tags.
def test_find_matching_wheels_no_duplicate_yield(tmp_path):
    # A wheel with two platform tags in its filename (compressed tag set).
    # packaging will expand "pyodide_2024_0_wasm32.pyemscripten_2024_0_wasm32"
    # into two separate Tag objects, both of which appear in supported_tags.
    wheel_name = (
        "example-1.0-cp312-cp312-pyodide_2024_0_wasm32.pyemscripten_2024_0_wasm32.whl"
    )
    wheel_path = tmp_path / wheel_name
    wheel_path.write_bytes(b"")

    supported_tags = [
        Tag("cp312", "cp312", "pyodide_2024_0_wasm32"),
        Tag("cp312", "cp312", "pyemscripten_2024_0_wasm32"),
    ]

    matches = list(_find_matching_wheels([wheel_path], supported_tags))
    assert matches == [wheel_path], (
        f"Expected exactly one match but got {len(matches)}: {matches}"
    )


def test_find_matching_wheel_compressed_tags_no_runtime_error(tmp_path):
    # Regression: when a single wheel matches two supported tags (compressed tag
    # set), find_matching_wheel used to raise RuntimeError("Found multiple
    # matching wheels") because the same path was yielded twice.
    wheel_name = (
        "example-1.0-cp312-cp312-pyodide_2024_0_wasm32.pyemscripten_2024_0_wasm32.whl"
    )
    wheel_path = tmp_path / wheel_name
    wheel_path.write_bytes(b"")

    supported_tags = [
        Tag("cp312", "cp312", "pyodide_2024_0_wasm32"),
        Tag("cp312", "cp312", "pyemscripten_2024_0_wasm32"),
    ]

    # Should return the single wheel, not raise RuntimeError.
    result = find_matching_wheel([wheel_path], supported_tags)
    assert result == wheel_path


def test_raise_for_status(httpserver):
    httpserver.expect_request("/ok.tar.gz").respond_with_data(b"data")
    httpserver.expect_request("/missing.tar.gz").respond_with_data(
        "Not Found", status=404
    )

    url = httpserver.url_for("/ok.tar.gz")
    raise_for_status(requests.get(url), url)

    url = httpserver.url_for("/missing.tar.gz")
    with pytest.raises(DownloadError, match=f"Failed to download {url}: 404 NOT FOUND"):
        raise_for_status(requests.get(url), url)
