import shutil
import sys
import tomllib
import zipfile
from importlib import import_module
from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

from pyodide_build import build_env, common
from pyodide_build.cli import (
    build,
    build_recipes,
    clean,
    config,
    py_compile,
    skeleton,
)
from pyodide_build.config import PYODIDE_CLI_CONFIGS
from pyodide_build.out_of_tree import build as out_of_tree_build

runner = CliRunner()

RECIPE_DIR = Path(__file__).parent / "recipe" / "_test_recipes"


def assert_runner_succeeded(result):
    __tracebackhide__ = True
    print(result.output)
    if result.exception:
        import traceback

        traceback.print_exception(result.exception)
    assert result.exit_code == 0


def test_cli_entry_point_names_match_click_command_names():
    pyproject = Path(__file__).parents[2] / "pyproject.toml"
    entry_points = tomllib.loads(pyproject.read_text())["project"]["entry-points"][
        "pyodide.cli"
    ]

    for entry_point_name, value in entry_points.items():
        module_name, object_name = value.split(":")
        command = getattr(import_module(module_name), object_name)
        assert isinstance(command, click.Command)
        assert command.name == entry_point_name


def test_cli_import_does_not_resolve_xbuildenv_path(monkeypatch):
    """Importing the build/xbuildenv CLI modules must NOT call default_xbuildenv_path.

    Resolving the default path does a ConfigManager build, filesystem probes,
    and can even raise RuntimeError when no writable directory exists.  All of
    that should be deferred until the command body runs, not happen at import
    time on every ``pyodide`` invocation.
    """
    called = []
    monkeypatch.setattr(
        common, "default_xbuildenv_path", lambda: called.append(1) or None
    )

    # Re-import the modules so module-level code runs again under the monkeypatch.
    import importlib

    import pyodide_build.cli.build as _build_mod
    import pyodide_build.cli.xbuildenv as _xbuildenv_mod

    importlib.reload(_build_mod)
    importlib.reload(_xbuildenv_mod)

    assert not called, (
        "default_xbuildenv_path must not be called at CLI module import time"
    )


def test_skeleton_pypi(tmp_path):
    test_pkg = "pytest-pyodide"
    old_version = "0.21.0"
    new_version = "0.22.0"

    result = runner.invoke(
        skeleton.app,
        [
            "pypi",
            test_pkg,
            "--recipe-dir",
            str(tmp_path),
            "--version",
            old_version,
        ],
    )
    assert_runner_succeeded(result)
    assert "pytest-pyodide/meta.yaml" in result.output

    result = runner.invoke(
        skeleton.app,
        [
            "pypi",
            test_pkg,
            "--recipe-dir",
            str(tmp_path),
            "--version",
            new_version,
            "--update",
        ],
    )
    assert_runner_succeeded(result)
    assert f"Updated {test_pkg} from {old_version} to {new_version}" in result.output

    result = runner.invoke(
        skeleton.app, ["pypi", test_pkg, "--recipe-dir", str(tmp_path)]
    )
    assert result.exit_code != 0
    assert "already exists" in str(result.output)
    assert isinstance(result.exception, SystemExit)


@pytest.mark.parametrize(
    "args,func,pre",
    [
        (["--pre"], "make_package", True),
        (["--update", "--pre"], "update_package", True),
        (["--update"], "update_package", False),
    ],
)
def test_skeleton_pypi_pre(tmp_path, monkeypatch, args, func, pre):
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        f"pyodide_build.recipe.skeleton.{func}",
        lambda *_, **kwargs: calls.append(kwargs),
    )

    result = runner.invoke(
        skeleton.app, ["pypi", "fakepkg", "--recipe-dir", str(tmp_path), *args]
    )

    assert_runner_succeeded(result)
    assert len(calls) == 1
    assert calls[0]["pre"] is pre


@pytest.mark.parametrize(
    ("command", "args"),
    [
        (build_recipes.build_recipes, ["pkg"]),
        (build_recipes.build_recipes_no_deps, ["pkg"]),
        (clean.app, ["recipes"]),
    ],
    ids=["build-recipes", "build-recipes-no-deps", "clean-recipes"],
)
@pytest.mark.parametrize("path", ["missing", "file", None])
def test_invalid_recipe_dir(command, args, path, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "file").touch()

    def unexpected_init():
        pytest.fail("Invalid recipe directories should fail before toolchain setup")

    monkeypatch.setattr(build_recipes, "init_environment", unexpected_init)
    if path is not None:
        args = [*args, "--recipe-dir", path]

    result = runner.invoke(command, args, catch_exceptions=False)

    assert result.exit_code == 2
    assert "--recipe-dir" in result.output
    expected = tmp_path.resolve() / (path or "packages")
    assert f"{expected} is not an existing directory" in result.output


@pytest.mark.parametrize(
    "command", [build_recipes.build_recipes, build_recipes.build_recipes_no_deps]
)
def test_build_recipes_default_out_of_tree(
    command, tmp_path, dummy_xbuildenv, mock_emscripten
):
    pkg = "pkg_test_graph3"
    recipe = tmp_path / "packages" / pkg
    shutil.copytree(
        RECIPE_DIR / pkg,
        recipe,
        ignore=shutil.ignore_patterns("build", "dist", "build.log"),
    )

    result = runner.invoke(command, [pkg])

    assert_runner_succeeded(result)
    assert len(list((recipe / "dist").glob("*.whl"))) == 1


def test_build_recipe_plain(tmp_path, dummy_xbuildenv, mock_emscripten):
    output_dir = tmp_path / "dist"

    pkgs = {
        "pkg_test_tag_always": {},
        "pkg_test_graph1": {"pkg_test_graph2"},
        "pkg_test_graph3": {},
    }

    pkgs_to_build = pkgs.keys() | {p for v in pkgs.values() for p in v} | {"pydecimal"}

    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()

    result = runner.invoke(
        build_recipes.build_recipes,
        [
            *pkgs.keys(),
            "--recipe-dir",
            str(RECIPE_DIR),
            "--install",
            "--install-dir",
            str(output_dir),
        ],
    )
    assert_runner_succeeded(result)

    for pkg in pkgs_to_build:
        assert f"built {pkg} in" in result.output

    built_wheels = set(output_dir.glob("*.whl"))
    assert len(built_wheels) == len(pkgs_to_build)


def test_build_recipe_clean(tmp_path, dummy_xbuildenv, mock_emscripten):
    output_dir = tmp_path / "dist"

    pkgs_to_build = ["pkg_test_graph1", "pkg_test_graph3"]

    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()

    result = runner.invoke(
        build_recipes.build_recipes,
        [
            *pkgs_to_build,
            "--recipe-dir",
            str(RECIPE_DIR),
            "--install",
            "--install-dir",
            str(output_dir),
            "--clean",
        ],
    )
    assert_runner_succeeded(result)

    for pkg in pkgs_to_build:
        assert f"built {pkg} in" in result.stdout

    built_wheels = set(output_dir.glob("*.whl"))
    assert len(built_wheels) >= len(pkgs_to_build)

    for pkg in pkgs_to_build:
        build_dir = RECIPE_DIR / pkg / "build"
        assert not build_dir.exists(), f"Build directory should be cleaned: {build_dir}"


def test_build_recipe_clean_custom_build_dir(
    tmp_path, dummy_xbuildenv, mock_emscripten
):
    """Test that --clean with custom --build-dir cleans package build directory correctly."""
    output_dir = tmp_path / "dist"
    custom_build_dir = tmp_path / "custom_build_dir"
    custom_build_dir.mkdir()

    pkgs_to_build = ["pkg_test_graph1", "pkg_test_graph3"]

    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()

    result = runner.invoke(
        build_recipes.build_recipes,
        [
            *pkgs_to_build,
            "--recipe-dir",
            str(RECIPE_DIR),
            "--build-dir",
            str(custom_build_dir),
            "--install",
            "--install-dir",
            str(output_dir),
            "--clean",
        ],
    )
    assert_runner_succeeded(result)

    for pkg in pkgs_to_build:
        assert f"built {pkg} in" in result.stdout

    built_wheels = set(output_dir.glob("*.whl"))
    assert len(built_wheels) >= len(pkgs_to_build)

    # Verify that package-specific build directories are cleaned
    for pkg in pkgs_to_build:
        build_dir = custom_build_dir / pkg / "build"
        assert not build_dir.exists(), f"Build directory should be cleaned: {build_dir}"

    # Verify that the custom build directory itself still exists and is not deleted
    assert custom_build_dir.exists(), "Custom build directory should still exist"


def test_build_recipe_no_deps_plain(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkgs_to_build = ["pkg_test_graph1", "pkg_test_graph3"]
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            *pkgs_to_build,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )
    assert_runner_succeeded(result)

    for pkg in pkgs_to_build:
        assert f"Succeeded building package {pkg}" in result.output

    for pkg in pkgs_to_build:
        dist_dir = RECIPE_DIR / pkg / "dist"
        assert len(list(dist_dir.glob("*.whl"))) == 1


def test_build_recipe_no_deps_clean(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkgs_to_build = ["pkg_test_graph1", "pkg_test_graph3"]
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            *pkgs_to_build,
            "--recipe-dir",
            str(RECIPE_DIR),
            "--clean",
        ],
    )
    assert_runner_succeeded(result)

    for pkg in pkgs_to_build:
        assert f"Succeeded building package {pkg}" in result.stdout

    for pkg in pkgs_to_build:
        dist_dir = RECIPE_DIR / pkg / "dist"
        build_dir = RECIPE_DIR / pkg / "build"
        assert len(list(dist_dir.glob("*.whl"))) == 1
        assert not build_dir.exists(), f"Build directory should be cleaned: {build_dir}"


def test_build_recipe_no_deps_clean_custom_build_dir(
    tmp_path, dummy_xbuildenv, mock_emscripten
):
    """Test that --clean with custom --build-dir cleans package build directory correctly."""
    custom_build_dir = tmp_path / "custom_build_dir"
    custom_build_dir.mkdir()

    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkgs_to_build = ["pkg_test_graph1", "pkg_test_graph3"]
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            *pkgs_to_build,
            "--recipe-dir",
            str(RECIPE_DIR),
            "--build-dir",
            str(custom_build_dir),
            "--clean",
        ],
    )
    assert_runner_succeeded(result)

    for pkg in pkgs_to_build:
        assert f"Succeeded building package {pkg}" in result.stdout

    # Verify that package-specific build directories are cleaned
    assert custom_build_dir.exists(), "Custom build directory should still exist"
    for pkg in pkgs_to_build:
        build_dir = custom_build_dir / pkg / "build"
        assert not build_dir.exists(), f"Build directory should be cleaned: {build_dir}"


def test_build_recipe_no_deps_force_rebuild(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkg = "pkg_test_graph1"
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )
    assert_runner_succeeded(result)

    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )

    assert_runner_succeeded(result)
    assert f"Succeeded building package {pkg}" in result.output

    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
            "--force-rebuild",
        ],
    )

    assert result.exit_code == 0
    assert f"Succeeded building package {pkg}" in result.output


def test_build_recipe_no_deps_continue(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()

    pkg = "pkg_test_graph1"
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )

    assert_runner_succeeded(result)
    assert f"Succeeded building package {pkg}" in result.output

    pyproject_toml = next((RECIPE_DIR / pkg / "build").rglob("pyproject.toml"))

    with open(pyproject_toml, encoding="utf-8") as f:
        pyproject_data = f.read()

    pyproject_data = pyproject_data.replace(
        "authors = []", 'authors = [{"name" = "Samuel Jackson"}]'
    )
    pyproject_toml.write_text(pyproject_data)

    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
            "--continue",
        ],
    )

    assert_runner_succeeded(result)
    assert f"Succeeded building package {pkg}" in result.output
    wheel = next((RECIPE_DIR / pkg / "dist").rglob("*.whl"))

    metadata = tmp_path / "METADATA"
    common.extract_wheel_metadata_file(wheel, metadata)
    assert metadata.read_text().endswith("Samuel Jackson\n")


def test_config_list(dummy_xbuildenv):
    result = runner.invoke(
        config.app,
        [
            "list",
        ],
    )

    envs = result.output.splitlines()
    keys = [env.split("=")[0] for env in envs]

    for cfg_name in PYODIDE_CLI_CONFIGS:
        assert cfg_name in keys


@pytest.mark.parametrize("cfg_name,env_var", PYODIDE_CLI_CONFIGS.items())
def test_config_get(cfg_name, env_var, dummy_xbuildenv):
    result = runner.invoke(
        config.app,
        [
            "get",
            cfg_name,
        ],
    )

    assert result.output.strip() == build_env.get_build_flag(env_var)


@pytest.mark.parametrize("target", ["dir", "file"])
@pytest.mark.parametrize("compression_level", [0, 6])
def test_py_compile(tmp_path, target, compression_level):
    wheel_path = tmp_path / "python.zip"
    with zipfile.ZipFile(wheel_path, "w", compresslevel=3) as zf:
        zf.writestr("a1.py", "def f():\n    pass")

    if target == "dir":
        target_path = tmp_path
    else:
        target_path = wheel_path

    result = runner.invoke(
        py_compile.main,
        [
            str(target_path),
            "--compression-level",
            str(compression_level),
        ],
    )
    assert result.exit_code == 0, result.output

    with zipfile.ZipFile(tmp_path / "python.zip", "r") as fh:
        if compression_level > 0:
            assert fh.filelist[0].compress_type == zipfile.ZIP_DEFLATED
        else:
            assert fh.filelist[0].compress_type == zipfile.ZIP_STORED


def test_build1(tmp_path, monkeypatch, dummy_xbuildenv, mock_emscripten):
    from pyodide_build import pypabuild

    def mocked_build(
        srcdir: Path,
        outdir: Path,
        env: Any,
        backend_flags: Any,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ) -> str:
        results["srcdir"] = srcdir
        results["outdir"] = outdir
        results["backend_flags"] = backend_flags
        dummy_wheel = outdir / "package-1.0.0-py3-none-any.whl"
        # Create a real (empty) zip so that the .so-detection step can read it.
        with zipfile.ZipFile(dummy_wheel, "w"):
            pass
        return str(dummy_wheel)

    from contextlib import nullcontext

    monkeypatch.setattr(common, "modify_wheel", lambda whl: nullcontext())
    monkeypatch.setattr(
        common, "retag_wheel", lambda wheel_path, platform: Path(wheel_path)
    )
    monkeypatch.setattr(build_env, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(build_env, "replace_so_abi_tags", lambda whl: None)

    monkeypatch.setattr(pypabuild, "build", mocked_build)

    results: dict[str, Any] = {}
    srcdir = tmp_path / "in"
    outdir = tmp_path / "out"
    srcdir.mkdir()
    result = runner.invoke(
        build.main, [str(srcdir), "--outdir", str(outdir), "x", "y", "z"]
    )

    assert result.exit_code == 0, result.output
    assert results["srcdir"] == srcdir
    assert results["outdir"] == outdir
    assert results["backend_flags"] == {"x": "", "y": "", "z": ""}


def test_build2_replace_so_abi_tags(
    tmp_path, monkeypatch, dummy_xbuildenv, mock_emscripten
):
    """
    We intentionally include an "so" (actually an empty file) with Linux slug in
    the name into the wheel generated from the package in
    replace_so_abi_tags_test_package. Test that `pyodide build` renames it to
    have the Emscripten slug. In order to ensure that this works on non-linux
    machines too, we monkey patch config vars to look like a linux machine.
    """
    import sysconfig

    config_vars = sysconfig.get_config_vars()
    config_vars["EXT_SUFFIX"] = ".cpython-311-x86_64-linux-gnu.so"
    config_vars["SOABI"] = "cpython-311-x86_64-linux-gnu"

    def my_get_config_vars(*args):
        return config_vars

    monkeypatch.setattr(sysconfig, "get_config_vars", my_get_config_vars)

    srcdir = Path(__file__).parent / "replace_so_abi_tags_test_package"
    outdir = tmp_path / "out"
    runner.invoke(build.main, [str(srcdir), "--outdir", str(outdir)])
    wheel_file = next(outdir.glob("*.whl"))
    print(zipfile.ZipFile(wheel_file).namelist())
    so_file = next(
        x for x in zipfile.ZipFile(wheel_file).namelist() if x.endswith(".so")
    )
    assert so_file.endswith(".cpython-311-wasm32-emscripten.so")


@pytest.mark.parametrize(
    "name", ["missing-1.0.0.tar.gz", "missing-1.0.0-py3-none-any.whl"]
)
def test_build_from_url_http_error(tmp_path, httpserver, capsys, name):
    httpserver.expect_request(f"/{name}").respond_with_data("Not Found", status=404)
    url = httpserver.url_for(f"/{name}")

    with pytest.raises(SystemExit) as exc_info:
        build._build_from_url(url, tmp_path, build.BuildArgs("", {}, True, False))

    assert exc_info.value.code == 1
    assert f"Failed to download {url}: 404 NOT FOUND" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_build_exports(monkeypatch, dummy_xbuildenv):
    def download_url_shim(url, tmppath):
        (tmppath / "build").mkdir()
        return "blah"

    def unpack_archive_shim(*args):
        pass

    exports_ = None

    def run_shim(
        builddir,
        output_directory,
        exports,
        backend_flags,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ):
        nonlocal exports_
        exports_ = exports

    monkeypatch.setattr(build, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(build, "_download_url", download_url_shim)
    monkeypatch.setattr(shutil, "unpack_archive", unpack_archive_shim)
    monkeypatch.setattr(out_of_tree_build, "run", run_shim)

    def run(*args):
        nonlocal exports_
        exports_ = None
        result = runner.invoke(
            build.main,
            [".", *args],
        )
        print("output", result.output)
        return result

    run()
    assert exports_ == "requested"
    r = run("--exports", "pyinit")
    assert r.exit_code == 0
    assert exports_ == "pyinit"
    r = run("--exports", "a,")
    assert r.exit_code == 0
    assert exports_ == ["a"]
    monkeypatch.setenv("PYODIDE_BUILD_EXPORTS", "whole_archive")
    r = run()
    assert r.exit_code == 0
    assert exports_ == "whole_archive"
    r = run("--exports", "a,")
    assert r.exit_code == 0
    assert exports_ == ["a"]
    r = run("--exports", "a,b,c")
    assert r.exit_code == 0
    assert exports_ == ["a", "b", "c"]
    r = run("--exports", "x")
    assert r.exit_code == 1
    assert (
        r.output.strip().replace("\n", " ").replace("  ", " ")
        == 'Expected exports to be one of "pyinit", "requested", "whole_archive", or a comma separated list of symbols to export. Got "x".'
    )


def test_build_config_settings(monkeypatch, dummy_xbuildenv):
    config_settings_passed = None

    def run(
        srcdir,
        outdir,
        exports,
        config_settings,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ):
        nonlocal config_settings_passed
        config_settings_passed = config_settings

    monkeypatch.setattr(build, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(out_of_tree_build, "run", run)

    result = runner.invoke(
        build.main,
        [".", "-C--key1", "-C--key2=value2", "-C=value3", "-Ckey4=value4"],
    )

    assert result.exit_code == 0, result.output
    assert config_settings_passed == {
        "--key1": "",
        "--key2": "value2",
        "": "value3",
        "key4": "value4",
    }

    result = runner.invoke(
        build.main,
        [
            ".",
            "--config-setting",
            "--key1",
            "--config-setting=--key2=--value2",
            "--config-setting=key3",
            "--config-setting",
            "--key4=--value4",
        ],
    )

    assert result.exit_code == 0, result.output
    assert config_settings_passed == {
        "--key1": "",
        "--key2": "--value2",
        "key3": "",
        "--key4": "--value4",
    }

    result = runner.invoke(
        build.main,
        [
            ".",
            "-C--key1=value1",
            "--config-setting=--key2=value2",
            "--key3",
            "--key4=--value4",
        ],
    )

    assert result.exit_code == 0, result.output
    assert config_settings_passed == {
        "--key1": "value1",
        "--key2": "value2",
        "--key3": "",
        "--key4": "--value4",
    }


def test_build_cpython_module(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkg = "pydecimal"
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )
    assert_runner_succeeded(result)

    assert f"Succeeded building package {pkg}" in result.output

    dist_dir = RECIPE_DIR / pkg / "dist"
    results = list(dist_dir.glob("*.whl"))
    assert len(results) == 1
    result = results[0]
    pyver = f"cp{sys.version_info.major}{sys.version_info.minor}"
    platform = build_env.wheel_platform()
    assert result.name == f"pydecimal-1.0.0-{pyver}-{pyver}-{platform}.whl"


def test_wheel_download_version_mismatch(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkg = "xarray"
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )
    assert result.exit_code == 1
    assert result.exception is not None
    assert (
        result.exception.args[0]
        == "Version mismatch in xarray: version in meta.yaml is '2025.01.2' but version from wheel name is '2025.1.2'"
    )


def test_wheel_build_version_mismatch(tmp_path, dummy_xbuildenv, mock_emscripten):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkg = "pkg_test_version_mismatch"
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )
    assert result.exit_code == 1
    assert result.exception is not None
    assert (
        result.exception.args[0]
        == "Version mismatch in pkg_test_version_mismatch: version in meta.yaml is '1.0.0' but version from wheel name is '1.0.1'"
    )


def test_build_constraint(tmp_path, dummy_xbuildenv, mock_emscripten, capsys):
    for build_dir in RECIPE_DIR.rglob("build"):
        shutil.rmtree(build_dir)

    pkg = "pkg_test_constraint"
    for recipe in RECIPE_DIR.glob("**/meta.yaml"):
        recipe.touch()
    result = runner.invoke(
        build_recipes.build_recipes_no_deps,
        [
            pkg,
            "--recipe-dir",
            str(RECIPE_DIR),
        ],
    )
    assert_runner_succeeded(result)

    assert f"Succeeded building package {pkg}" in result.output
    build_dir = RECIPE_DIR / pkg / "build"
    assert (build_dir / "setuptools.version").read_text() == "74.1.3"
    assert (build_dir / "pytest.version").read_text() == "7.0.0"


@pytest.mark.parametrize(
    "isolation_flag",
    [
        None,
        "--no-isolation",
    ],
)
def test_build_isolation_flags(
    tmp_path, monkeypatch, dummy_xbuildenv, mock_emscripten, isolation_flag
):
    """Test that build works with different isolation flags."""
    from pyodide_build import pypabuild

    build_calls = []

    def mocked_build(
        srcdir,
        outdir,
        env,
        config_settings,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ):
        build_calls.append(
            {
                "srcdir": srcdir,
                "isolation": isolation,
                "skip_dependency_check": skip_dependency_check,
            }
        )
        dummy_wheel = outdir / "package-1.0.0-py3-none-any.whl"
        # Create a real (empty) zip so that the .so-detection step can read it.
        with zipfile.ZipFile(dummy_wheel, "w"):
            pass
        return str(dummy_wheel)

    monkeypatch.setattr(pypabuild, "build", mocked_build)
    monkeypatch.setattr(build_env, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(build_env, "replace_so_abi_tags", lambda whl: None)
    monkeypatch.setattr(
        common, "retag_wheel", lambda wheel_path, platform: Path(wheel_path)
    )

    from contextlib import nullcontext

    monkeypatch.setattr(common, "modify_wheel", lambda whl: nullcontext())

    srcdir = tmp_path / "in"
    outdir = tmp_path / "out"
    srcdir.mkdir()

    args = [str(srcdir), "--outdir", str(outdir)]
    if isolation_flag:
        args.append(isolation_flag)

    result = runner.invoke(build.main, args)

    assert result.exit_code == 0, result.output
    assert len(build_calls) == 1

    expected_isolation = isolation_flag is None
    assert build_calls[0]["isolation"] == expected_isolation


@pytest.mark.parametrize(
    "skip_check_flag",
    [
        None,
        "--skip-dependency-check",
        "-x",
    ],
)
def test_build_skip_dependency_check(
    tmp_path, monkeypatch, dummy_xbuildenv, mock_emscripten, skip_check_flag
):
    """Test that build works with different skip dependency check flags."""
    from pyodide_build import pypabuild

    build_calls = []

    def mocked_build(
        srcdir,
        outdir,
        env,
        config_settings,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ):
        build_calls.append(
            {
                "srcdir": srcdir,
                "isolation": isolation,
                "skip_dependency_check": skip_dependency_check,
            }
        )
        dummy_wheel = outdir / "package-1.0.0-py3-none-any.whl"
        # Create a real (empty) zip so that the .so-detection step can read it.
        with zipfile.ZipFile(dummy_wheel, "w"):
            pass
        return str(dummy_wheel)

    monkeypatch.setattr(pypabuild, "build", mocked_build)
    monkeypatch.setattr(build_env, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(build_env, "replace_so_abi_tags", lambda whl: None)
    monkeypatch.setattr(
        common, "retag_wheel", lambda wheel_path, platform: Path(wheel_path)
    )

    from contextlib import nullcontext

    monkeypatch.setattr(common, "modify_wheel", lambda whl: nullcontext())

    srcdir = tmp_path / "in"
    outdir = tmp_path / "out"
    srcdir.mkdir()

    args = [str(srcdir), "--outdir", str(outdir)]
    if skip_check_flag:
        args.append(skip_check_flag)

    result = runner.invoke(build.main, args)

    assert result.exit_code == 0, result.output
    assert len(build_calls) == 1

    expected_skip = skip_check_flag is not None
    assert build_calls[0]["skip_dependency_check"] == expected_skip


@pytest.mark.parametrize(
    "isolation,skip_check",
    [
        (True, False),
        (False, False),
        (True, True),
        (False, True),
    ],
)
def test_build_combined_flags(
    tmp_path, monkeypatch, dummy_xbuildenv, mock_emscripten, isolation, skip_check
):
    """Test combinations of isolation and skip dependency check flags."""
    from pyodide_build import pypabuild

    build_calls = []

    def mocked_build(
        srcdir,
        outdir,
        env,
        config_settings,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ):
        build_calls.append(
            {
                "srcdir": srcdir,
                "isolation": isolation,
                "skip_dependency_check": skip_dependency_check,
            }
        )
        dummy_wheel = outdir / "package-1.0.0-py3-none-any.whl"
        # Create a real (empty) zip so that the .so-detection step can read it.
        with zipfile.ZipFile(dummy_wheel, "w"):
            pass
        return str(dummy_wheel)

    monkeypatch.setattr(pypabuild, "build", mocked_build)
    monkeypatch.setattr(build_env, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(build_env, "replace_so_abi_tags", lambda whl: None)
    monkeypatch.setattr(
        common, "retag_wheel", lambda wheel_path, platform: Path(wheel_path)
    )

    from contextlib import nullcontext

    monkeypatch.setattr(common, "modify_wheel", lambda whl: nullcontext())

    srcdir = tmp_path / "in"
    outdir = tmp_path / "out"
    srcdir.mkdir()

    args = [str(srcdir), "--outdir", str(outdir)]
    if not isolation:
        args.append("--no-isolation")
    if skip_check:
        args.append("--skip-dependency-check")

    result = runner.invoke(build.main, args)

    assert result.exit_code == 0, result.output
    assert len(build_calls) == 1
    assert build_calls[0]["isolation"] == isolation
    assert build_calls[0]["skip_dependency_check"] == skip_check


@pytest.mark.parametrize(
    "verbosity_args,expected_verbosity",
    [
        ([], 0),
        (["-v"], 1),
        (["-vv"], 2),
        (["--verbose"], 1),
        (["-v", "-v"], 2),
    ],
)
def test_build_verbosity_flag(
    tmp_path,
    monkeypatch,
    dummy_xbuildenv,
    mock_emscripten,
    verbosity_args,
    expected_verbosity,
):
    """Test that -v/-vv verbosity flags are accepted and propagate correctly."""
    from pyodide_build import pypabuild

    build_calls = []

    def mocked_build(
        srcdir,
        outdir,
        env,
        config_settings,
        isolation=True,
        skip_dependency_check=False,
        verbosity=0,
    ):
        build_calls.append({"verbosity": verbosity})
        dummy_wheel = outdir / "package-1.0.0-py3-none-any.whl"
        # Create a real (empty) zip so that the .so-detection step can read it.
        with zipfile.ZipFile(dummy_wheel, "w"):
            pass
        return str(dummy_wheel)

    monkeypatch.setattr(pypabuild, "build", mocked_build)
    monkeypatch.setattr(build_env, "ensure_emscripten", lambda skip_install=False: None)
    monkeypatch.setattr(build_env, "replace_so_abi_tags", lambda whl: None)
    monkeypatch.setattr(
        common, "retag_wheel", lambda wheel_path, platform: Path(wheel_path)
    )

    from contextlib import nullcontext

    monkeypatch.setattr(common, "modify_wheel", lambda whl: nullcontext())

    srcdir = tmp_path / "in"
    outdir = tmp_path / "out"
    srcdir.mkdir()

    args = [str(srcdir), "--outdir", str(outdir)] + verbosity_args
    result = runner.invoke(build.main, args)

    assert result.exit_code == 0, result.output
    assert len(build_calls) == 1
    assert build_calls[0]["verbosity"] == expected_verbosity
