import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import attrs
import pytest
from auditwheel_emscripten.emscripten_tools.webassembly import parse_dylink_section
from auditwheel_emscripten.lib_utils import get_all_shared_libs_in_dir

from pyodide_build import common
from pyodide_build.build_env import BuildArgs, get_build_flag, pyodide_tags
from pyodide_build.recipe import builder as _builder
from pyodide_build.recipe.bash_runner import BashRunnerWithSharedEnvironment
from pyodide_build.recipe.builder import (
    RecipeBuilder,
    RecipeBuilderPackage,
    RecipeBuilderSharedLibrary,
    RecipeBuilderStaticLibrary,
    _load_recipe,
)
from pyodide_build.recipe.spec import _SourceSpec

RECIPE_DIR = Path(__file__).parent / "_test_recipes"
WHEEL_DIR = Path(__file__).parent.parent / "_test_wheels"


@pytest.fixture
def tmp_builder(tmp_path):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_1",
        build_args=BuildArgs(),
        build_dir=tmp_path,
        force_rebuild=False,
        continue_=False,
    )

    yield builder


def test_constructor(tmp_path):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "beautifulsoup4",
        build_args=BuildArgs(),
        build_dir=tmp_path / "beautifulsoup4" / "build",
        force_rebuild=False,
        continue_=False,
    )

    assert builder.name == "beautifulsoup4"
    assert builder.version == "4.13.3"
    assert builder.fullname == "beautifulsoup4-4.13.3"

    assert builder.pkg_root == RECIPE_DIR / "beautifulsoup4"
    assert builder.build_dir == tmp_path / "beautifulsoup4" / "build"
    assert (
        builder.src_extract_dir
        == tmp_path / "beautifulsoup4" / "build" / "beautifulsoup4-4.13.3"
    )
    assert (
        builder.src_dist_dir
        == tmp_path / "beautifulsoup4" / "build" / "beautifulsoup4-4.13.3" / "dist"
    )
    assert builder.dist_dir == RECIPE_DIR / "beautifulsoup4" / "dist"
    assert builder.library_install_prefix == tmp_path / ".libs"


def test_get_builder(tmp_path):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_1",
        build_args=BuildArgs(),
        build_dir=tmp_path,
        force_rebuild=False,
        continue_=False,
    )

    assert isinstance(builder, RecipeBuilder)
    assert isinstance(builder, RecipeBuilderPackage)

    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "libtest",
        build_args=BuildArgs(),
        build_dir=tmp_path,
        force_rebuild=False,
        continue_=False,
    )

    assert isinstance(builder, RecipeBuilder)
    assert isinstance(builder, RecipeBuilderStaticLibrary)

    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "libtest_shared",
        build_args=BuildArgs(),
        build_dir=tmp_path,
        force_rebuild=False,
        continue_=False,
    )

    assert isinstance(builder, RecipeBuilder)
    assert isinstance(builder, RecipeBuilderSharedLibrary)


def test_load_recipe():
    root, recipe = _load_recipe(RECIPE_DIR / "pkg_1")
    assert root == RECIPE_DIR / "pkg_1"
    assert recipe.package.name == "pkg_1"

    root, recipe = _load_recipe(RECIPE_DIR / "pkg_1" / "meta.yaml")
    assert root == RECIPE_DIR / "pkg_1"
    assert recipe.package.name == "pkg_1"


def test_prepare_source(monkeypatch, tmp_path, dummy_xbuildenv):
    class subprocess_result:
        returncode = 0
        stdout = ""

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess_result)
    monkeypatch.setattr(_builder, "check_checksum", lambda *args, **kwargs: True)
    monkeypatch.setattr(shutil, "unpack_archive", lambda *args, **kwargs: True)
    monkeypatch.setattr(shutil, "move", lambda *args, **kwargs: True)

    test_pkgs = [
        RECIPE_DIR / "packaging/meta.yaml",
        # RECIPE_DIR / "micropip/meta.yaml",
    ]

    for pkg in test_pkgs:
        builder = RecipeBuilder.get_builder(
            recipe=pkg,
            build_args=BuildArgs(),
            build_dir=tmp_path / "build",
        )
        builder._prepare_source()
        assert builder.src_extract_dir.is_dir()


def test_check_executables(tmp_path, monkeypatch):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_test_executable",
        build_args=BuildArgs(),
        build_dir=tmp_path,
    )

    monkeypatch.setattr(
        common, "find_missing_executables", lambda executables: ["echo"]
    )
    with pytest.raises(
        RuntimeError, match="The following executables are required to build"
    ):
        builder._check_executables()


def test_ensure_cross_build_packages_for_host_requirements(tmp_path, monkeypatch):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_1",
        build_args=BuildArgs(),
        build_dir=tmp_path,
    )
    assert builder.recipe.requirements.host == ["pkg_1_1", "pkg_3", "libtest_shared"]

    calls = []

    class DummyManager:
        def ensure_cross_build_packages_installed(self, packages):
            calls.append(dict(packages))

    monkeypatch.setattr(_builder, "in_xbuildenv", lambda: True)
    monkeypatch.setattr(_builder, "get_current_xbuildenv_manager", DummyManager)

    # Only the host requirements that are cross-build packages get installed.
    monkeypatch.setattr(
        _builder, "get_unisolated_packages", lambda: {"pkg_3": "1.0", "numpy": "2.0"}
    )
    builder._ensure_cross_build_packages_for_host_requirements()
    assert calls == [{"pkg_3": "1.0"}]

    # None of the host requirements are cross-build packages, so nothing happens.
    monkeypatch.setattr(_builder, "get_unisolated_packages", lambda: {"numpy": "2.0"})
    builder._ensure_cross_build_packages_for_host_requirements()
    assert calls == [{"pkg_3": "1.0"}]

    # Outside of an xbuildenv, the install is never triggered.
    monkeypatch.setattr(_builder, "in_xbuildenv", lambda: False)
    monkeypatch.setattr(_builder, "get_unisolated_packages", lambda: {"pkg_3": "1.0"})
    builder._ensure_cross_build_packages_for_host_requirements()
    assert calls == [{"pkg_3": "1.0"}]


def test_get_helper_vars(tmp_path):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_1",
        build_args=BuildArgs(),
        build_dir=tmp_path / "pkg_1" / "build",
    )

    helper_vars = builder._get_helper_vars()

    assert helper_vars["PKGDIR"] == str(RECIPE_DIR / "pkg_1")
    assert helper_vars["PKG_VERSION"] == "1.0.0"
    assert helper_vars["PKG_BUILD_DIR"] == str(
        tmp_path / "pkg_1" / "build" / "pkg_1-1.0.0"
    )
    assert helper_vars["DISTDIR"] == str(
        tmp_path / "pkg_1" / "build" / "pkg_1-1.0.0" / "dist"
    )
    assert helper_vars["WASM_LIBRARY_DIR"] == str(tmp_path / ".libs")
    pkgconfig_dirs = os.pathsep.join(
        [
            str(tmp_path / ".libs" / "lib" / "pkgconfig"),
            str(tmp_path / ".libs" / "share" / "pkgconfig"),
        ]
    )
    assert helper_vars["EM_PKG_CONFIG_PATH"] == pkgconfig_dirs
    assert helper_vars["PKG_CONFIG_LIBDIR"] == pkgconfig_dirs


def test_create_constraints_file_no_override(tmp_path, dummy_xbuildenv):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR
        / "pkg_test_executable",  # constraints not set, so no override
        build_args=BuildArgs(),
        build_dir=tmp_path,
    )

    path = builder._create_constraints_file()
    assert path == get_build_flag("PIP_CONSTRAINT")


def test_create_constraints_file_override(tmp_path, dummy_xbuildenv):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_test_constraint",
        build_args=BuildArgs(),
        build_dir=tmp_path,
    )

    paths = builder._create_constraints_file()
    assert paths == get_build_flag("PIP_CONSTRAINT") + " " + str(
        tmp_path / "constraints.txt"
    )

    data = Path(paths.split()[-1]).read_text().strip().split("\n")
    assert data[-3:] == ["numpy < 2.0", "pytest == 7.0", "setuptools < 75"], data


@pytest.mark.parametrize("existing", ["", "extra.txt"])
def test_compile_uv_constraints(dummy_xbuildenv, tmp_path, monkeypatch, existing):
    builder = RecipeBuilder.get_builder(
        recipe=RECIPE_DIR / "pkg_test_constraint",
        build_args=BuildArgs(),
        build_dir=tmp_path,
    )
    env: dict[str, str] = {}

    def record_build(srcdir, outdir, build_env, *args, **kwargs):
        env.update(build_env)
        return "pkg_test_constraint-1.0.0-py3-none-any.whl"

    monkeypatch.setattr(_builder.pypabuild, "build", record_build)
    monkeypatch.delenv("UV_CONSTRAINT", raising=False)
    with BashRunnerWithSharedEnvironment() as runner:
        if existing:
            runner.env["UV_CONSTRAINT"] = existing
        builder._compile(runner)

    constraints = env["PIP_CONSTRAINT"].split()
    assert env["UV_CONSTRAINT"].split() == existing.split() + constraints
    assert env["UV_BUILD_CONSTRAINT"].split() == constraints


@attrs.define
class MockSourceSpec(_SourceSpec):
    def _check_patches_extra(self) -> None:
        return None


@pytest.mark.parametrize("is_wheel", [False, True])
def test_needs_rebuild(tmpdir, is_wheel):
    pkg_root = Path(tmpdir)
    buildpath = pkg_root / "build"
    meta_yaml = pkg_root / "meta.yaml"
    version = "12"
    if is_wheel:
        dist_dir = pkg_root / "dist"
        dist_dir.mkdir()
        platform = next(iter(pyodide_tags())).platform
        pyver = f"cp{sys.version_info.major}{sys.version_info.minor}"
        # Build of current version with wrong abi
        (dist_dir / f"regex-12-cp311-cp311-{platform}.whl").touch()
        # Build of old version with current abi
        (dist_dir / f"regex-11-{pyver}-{pyver}-{platform}.whl").touch()
        # the version we're trying to build
        packaged = dist_dir / f"regex-12-{pyver}-{pyver}-{platform}.whl"
    else:
        packaged = buildpath / ".packaged"

    patch_file = pkg_root / "patch"
    extra_file = pkg_root / "extra"
    src_path = pkg_root / "src"
    src_path_file = src_path / "file"

    source_metadata = MockSourceSpec(
        patches=[
            str(patch_file),
        ],
        extras=[
            (str(extra_file), ""),
        ],
        path=str(src_path),
    )

    buildpath.mkdir()
    meta_yaml.touch()
    patch_file.touch()
    extra_file.touch()
    src_path.mkdir()
    src_path_file.touch()

    # No .packaged file, rebuild
    assert _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )

    # .packaged file exists, no rebuild
    packaged.touch()
    assert not _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )

    # newer meta.yaml file, rebuild
    packaged.touch()
    time.sleep(0.01)
    meta_yaml.touch()
    assert _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )

    # newer patch file, rebuild
    packaged.touch()
    time.sleep(0.01)
    patch_file.touch()
    assert _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )

    # newer extra file, rebuild
    packaged.touch()
    time.sleep(0.01)
    extra_file.touch()
    assert _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )

    # newer source path, rebuild
    packaged.touch()
    time.sleep(0.01)
    src_path_file.touch()
    assert _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )

    # newer .packaged file, no rebuild
    packaged.touch()
    assert not _builder.needs_rebuild(
        pkg_root, buildpath, source_metadata, is_wheel, version
    )


@pytest.mark.parametrize("modify_rpath", [False, True])
def test_copy_sharedlib(tmp_path, modify_rpath):
    wheel_file_name = "sharedlib_test_py-1.0-cp310-cp310-emscripten_3_1_21_wasm32.whl"
    wheel = WHEEL_DIR / "wheel" / wheel_file_name
    libdir = WHEEL_DIR / "lib"

    wheel_copy = tmp_path / wheel_file_name
    shutil.copy(wheel, wheel_copy)

    common.unpack_wheel(wheel_copy)
    name, ver, _ = wheel.name.split("-", 2)
    wheel_dir_name = f"{name}-{ver}"
    wheel_dir = tmp_path / wheel_dir_name

    dep_map = _builder.copy_sharedlibs(wheel_copy, wheel_dir, libdir, modify_rpath)

    lib_dir = wheel_dir / "sharedlib_test_py.libs"
    deps = ("sharedlib-test.so", "sharedlib-test-dep.so", "sharedlib-test-dep2.so")
    for dep in deps:
        assert dep in dep_map
        copied = dep_map[dep]
        assert copied.is_file()
        assert copied.parent == lib_dir
        # The copied library is renamed with a content hash
        stem = dep.split(".", 1)[0]
        assert copied.name != dep
        assert copied.name.startswith(f"{stem}-")

    # Every dependency declared by a shared library in the wheel must refer
    # to a (mangled) file that exists in the wheel
    copied_names = {path.name for path in lib_dir.iterdir()}
    for shared_lib in get_all_shared_libs_in_dir(wheel_dir):
        for needed in parse_dylink_section(shared_lib).needed:
            assert needed in copied_names, f"{shared_lib.name} needs {needed}"


def test_extract_tarballname():
    url = "https://www.test.com/ball.tar.gz"
    headers = [
        {},
        {"Content-Disposition": "inline"},
        {"Content-Disposition": "attachment"},
        {"Content-Disposition": 'attachment; filename="ball 2.tar.gz"'},
        {"Content-Disposition": "attachment; filename*=UTF-8''ball%203.tar.gz"},
    ]
    tarballnames = [
        "ball.tar.gz",
        "ball.tar.gz",
        "ball.tar.gz",
        "ball 2.tar.gz",
        "ball 3.tar.gz",
    ]

    for header, tarballname in zip(headers, tarballnames, strict=True):
        assert _builder._extract_tarballname(url, header) == tarballname


@pytest.mark.parametrize(
    "disposition,expected",
    [
        # Path traversal with Unix separators: strip to basename only (safe)
        ('attachment; filename="../../evil.tar.gz"', "evil.tar.gz"),
        # Absolute Unix path: strip to basename only (safe)
        ('attachment; filename="/abs/path.tar.gz"', "path.tar.gz"),
        # Empty filename falls back to URL name
        ('attachment; filename=""', "ball.tar.gz"),
        # Windows-style path traversal: strip to basename only (safe)
        ('attachment; filename="..\\\\..\\\\evil.tar.gz"', "evil.tar.gz"),
        # Normal safe filename is kept unchanged
        ('attachment; filename="safe-package-1.0.tar.gz"', "safe-package-1.0.tar.gz"),
    ],
)
def test_extract_tarballname_sanitization(disposition, expected):
    """
    Content-Disposition filenames with path components must be reduced to a
    safe basename that cannot escape the build directory.
    """
    url = "https://www.test.com/ball.tar.gz"
    result = _builder._extract_tarballname(url, {"Content-Disposition": disposition})
    assert result == expected
    # Extra invariant: the result must never contain a path separator.
    assert "/" not in result
    assert "\\" not in result
