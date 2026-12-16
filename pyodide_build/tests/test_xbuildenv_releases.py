import json
import os

import pytest
import requests

from pyodide_build.xbuildenv_releases import (
    CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_ENV_VAR,
    CROSS_BUILD_ENV_METADATA_URL_ENV_VAR,
    DEFAULT_CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_SECONDS,
    DEFAULT_CROSS_BUILD_ENV_METADATA_URL,
    CrossBuildEnvMetaSpec,
    CrossBuildEnvReleaseSpec,
    cross_build_env_metadata_cache_file,
    cross_build_env_metadata_cache_max_age,
    cross_build_env_metadata_url,
    load_cross_build_env_metadata,
    refresh_cross_build_env_metadata,
)

FAKE_METADATA = {
    "releases": {
        "0.1.0": {
            "version": "0.1.0",
            "url": "https://example.com/0.1.0.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.8.0",
            "emscripten_version": "1.39.8",
            "min_pyodide_build_version": "0.1.0",
            "max_pyodide_build_version": "0.2.0",
        },
        "0.2.0": {
            "version": "0.2.0",
            "url": "https://example.com/0.2.0.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.9.0",
            "emscripten_version": "1.39.8",
            "min_pyodide_build_version": "0.2.0",
            "max_pyodide_build_version": "0.3.0",
        },
        "0.3.0": {
            "version": "0.3.0",
            "url": "https://example.com/0.3.0.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.10.0",
            "emscripten_version": "1.39.8",
            "min_pyodide_build_version": "0.3.0",
            "max_pyodide_build_version": "0.4.0",
        },
        "0.4.0": {
            "version": "0.4.0",
            "url": "https://example.com/0.4.0.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.10.1",
            "emscripten_version": "1.39.8",
            "min_pyodide_build_version": "0.4.0",
            "max_pyodide_build_version": "0.5.0",
        },
        "0.5.0": {
            "version": "0.5.0",
            "url": "https://example.com/0.5.0.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.10.2",
            "emscripten_version": "1.40.0",
            "min_pyodide_build_version": "0.5.0",
            "max_pyodide_build_version": "0.6.0",
        },
        "0.6.0a1": {
            "version": "0.6.0a1",
            "url": "https://example.com/0.6.0a1.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.11.2",
            "emscripten_version": "1.40.0",
            "min_pyodide_build_version": "0.6.0",
            "max_pyodide_build_version": "0.7.0",
        },
        "0.6.0": {
            "version": "0.6.0",
            "url": "https://example.com/0.6.0.tar.gz",
            "sha256": "1234567890abcdef",
            "python_version": "3.11.2",
            "emscripten_version": "1.40.0",
            "min_pyodide_build_version": "0.6.0",
            "max_pyodide_build_version": "0.7.0",
        },
    },
}


def test_model():
    model = CrossBuildEnvMetaSpec.from_dict(FAKE_METADATA)
    assert "0.1.0" in model.releases
    assert "0.2.0" in model.releases
    assert "0.3.0" in model.releases
    assert "0.4.0" in model.releases
    assert model.releases["0.1.0"].python_version == "3.8.0"
    assert model.releases["0.1.0"].emscripten_version == "1.39.8"
    assert model.releases["0.1.0"].min_pyodide_build_version == "0.1.0"
    assert model.releases["0.1.0"].max_pyodide_build_version == "0.2.0"


def test_list_compatible_releases():
    model = CrossBuildEnvMetaSpec.from_dict(FAKE_METADATA)

    releases = model.list_compatible_releases(
        python_version="3.10.5",
        emscripten_version="1.39.8",
    )

    assert len(releases) == 2
    assert releases[0].version == "0.4.0"
    assert releases[1].version == "0.3.0"

    releases = model.list_compatible_releases(
        python_version="3.10.5",
    )

    assert len(releases) == 3
    assert releases[0].version == "0.5.0"

    releases = model.list_compatible_releases(
        python_version="3.7.0",
    )

    assert not releases


def test_list_compatible_releases_sort():
    model = CrossBuildEnvMetaSpec.from_dict(FAKE_METADATA)

    releases = model.list_compatible_releases()
    assert releases[0].version == "0.6.0"
    assert releases[1].version == "0.6.0a1"
    assert releases[2].version == "0.5.0"


def test_get_latest_compatible_release():
    model = CrossBuildEnvMetaSpec.from_dict(FAKE_METADATA)

    release = model.get_latest_compatible_release(
        python_version="3.10.5",
        emscripten_version="1.39.8",
    )

    assert release and release.version == "0.4.0"

    release = model.get_latest_compatible_release(
        python_version="3.10.5",
    )

    assert release and release.version == "0.5.0"

    release = model.get_latest_compatible_release(
        python_version="3.7.0",
    )

    assert release is None


def test_get_release():
    model = CrossBuildEnvMetaSpec.from_dict(FAKE_METADATA)

    release = model.get_release("0.1.0")
    assert release.version == "0.1.0"

    with pytest.raises(KeyError):
        model.get_release("0.123.0")


def test_is_compatible_full():
    release = CrossBuildEnvReleaseSpec(
        version="0.1.0",
        url="https://example.com/0.1.0.tar.gz",
        sha256="1234567890abcdef",
        python_version="3.8.0",
        emscripten_version="1.39.8",
        min_pyodide_build_version="0.1.0",
        max_pyodide_build_version="0.2.0",
    )

    assert release.is_compatible(
        python_version="3.8.0",
        emscripten_version="1.39.8",
        pyodide_build_version="0.1.0",
    )

    # Major Python version does not match
    assert not release.is_compatible(
        python_version="4.8.0",
        emscripten_version="1.39.8",
        pyodide_build_version="0.1.0",
    )

    # Minor Python version does not match
    assert not release.is_compatible(
        python_version="3.9.0",
        emscripten_version="1.39.8",
        pyodide_build_version="0.1.0",
    )

    # Patch Python version does not match (should pass)
    assert release.is_compatible(
        python_version="3.8.1",
        emscripten_version="1.39.8",
        pyodide_build_version="0.1.0",
    )

    # Emscripten version does not match
    assert not release.is_compatible(
        python_version="3.8.0",
        emscripten_version="1.39.9",
        pyodide_build_version="0.1.0",
    )

    # Pyodide build version is too low
    assert not release.is_compatible(
        python_version="3.8.0",
        emscripten_version="1.39.8",
        pyodide_build_version="0.0.1",
    )

    # Pyodide build version is too high
    assert not release.is_compatible(
        python_version="3.8.0",
        emscripten_version="1.39.8",
        pyodide_build_version="0.3.0",
    )

    # Python version is not checked
    assert release.is_compatible(
        python_version=None,
        emscripten_version="1.39.8",
        pyodide_build_version="0.1.0",
    )

    # Emscripten version is not checked
    assert release.is_compatible(
        python_version="3.8.0",
        emscripten_version=None,
        pyodide_build_version="0.1.0",
    )

    # Pyodide build version is not checked
    assert release.is_compatible(
        python_version="3.8.0",
        emscripten_version="1.39.8",
        pyodide_build_version=None,
    )


def test_published_at():
    release = CrossBuildEnvReleaseSpec(
        version="0.1.0",
        url="https://example.com/0.1.0.tar.gz",
        sha256="1234567890abcdef",
        python_version="3.8.0",
        emscripten_version="1.39.8",
        published_at="2024-01-18T21:52:25Z",
    )
    assert release.published_at == "2024-01-18T21:52:25Z"

    release_no_date = CrossBuildEnvReleaseSpec(
        version="0.1.0",
        url="https://example.com/0.1.0.tar.gz",
        sha256="1234567890abcdef",
        python_version="3.8.0",
        emscripten_version="1.39.8",
    )
    assert release_no_date.published_at == ""

    metadata = CrossBuildEnvMetaSpec.from_dict(FAKE_METADATA)
    for release in metadata.releases.values():
        assert release.published_at == ""


def test_is_compatible_without_pyodide_build_range():
    release = CrossBuildEnvReleaseSpec(
        version="0.1.0",
        url="https://example.com/0.1.0.tar.gz",
        sha256="1234567890abcdef",
        python_version="3.8.0",
        emscripten_version="1.39.8",
    )

    assert release.is_compatible(
        python_version="3.8.0",
        emscripten_version="1.39.8",
        pyodide_build_version="0.1.0",
    )


def test_cross_build_env_metadata_url():
    os.environ.pop(CROSS_BUILD_ENV_METADATA_URL_ENV_VAR, None)

    assert cross_build_env_metadata_url() == DEFAULT_CROSS_BUILD_ENV_METADATA_URL

    os.environ[CROSS_BUILD_ENV_METADATA_URL_ENV_VAR] = (
        "https://example.com/metadata.json"
    )
    assert cross_build_env_metadata_url() == "https://example.com/metadata.json"

    os.environ[CROSS_BUILD_ENV_METADATA_URL_ENV_VAR] = "/tmp/metadata.json"
    assert cross_build_env_metadata_url() == "/tmp/metadata.json"

    os.environ.pop("PYODIDE_CROSS_BUILD_ENV_METADATA_URL", None)


def test_load_cross_build_env_metadata_from_url(httpserver):
    httpserver.expect_oneshot_request(
        "/cross-build-env-metadata1.json"
    ).respond_with_json(FAKE_METADATA)

    # by passing the URL
    load_cross_build_env_metadata.cache_clear()
    metadata = load_cross_build_env_metadata(
        httpserver.url_for("/cross-build-env-metadata1.json")
    )

    assert "0.1.0" in metadata.releases

    httpserver.expect_oneshot_request(
        "/cross-build-env-metadata2.json"
    ).respond_with_data("Not found", status=404, content_type="text/plain")

    with pytest.raises(requests.exceptions.HTTPError):
        load_cross_build_env_metadata.cache_clear()
        load_cross_build_env_metadata(
            httpserver.url_for("/cross-build-env-metadata2.json")
        )


def test_load_cross_build_env_metadata_from_file(tmp_path):
    fake_metadata_file = tmp_path / "metadata.json"
    fake_metadata_file.write_text(json.dumps(FAKE_METADATA))

    # by passing the file path

    load_cross_build_env_metadata.cache_clear()
    metadata = load_cross_build_env_metadata(str(fake_metadata_file))

    assert "0.1.0" in metadata.releases

    # failure (file does not exist)

    fake_metadata_file.unlink()
    with pytest.raises(FileNotFoundError):
        load_cross_build_env_metadata.cache_clear()
        load_cross_build_env_metadata(str(fake_metadata_file))


def test_cross_build_env_metadata_cache_max_age(monkeypatch):
    monkeypatch.delenv(CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_ENV_VAR, raising=False)
    assert (
        cross_build_env_metadata_cache_max_age()
        == DEFAULT_CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_SECONDS
    )

    monkeypatch.setenv(CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_ENV_VAR, "60")
    assert cross_build_env_metadata_cache_max_age() == 60


def _patch_metadata_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "pyodide_build.xbuildenv_releases.platformdirs.user_cache_dir",
        lambda _appname: str(tmp_path / "cache"),
    )


def test_load_cross_build_env_metadata_uses_file_cache(
    httpserver, tmp_path, monkeypatch
):
    _patch_metadata_cache_dir(monkeypatch, tmp_path)
    httpserver.expect_oneshot_request(
        "/cross-build-env-metadata.json"
    ).respond_with_json(FAKE_METADATA)
    url = httpserver.url_for("/cross-build-env-metadata.json")

    load_cross_build_env_metadata.cache_clear()
    metadata = load_cross_build_env_metadata(url)
    assert "0.1.0" in metadata.releases

    cache_file = cross_build_env_metadata_cache_file(url)
    assert cache_file.exists()

    load_cross_build_env_metadata.cache_clear()
    cached_metadata = load_cross_build_env_metadata(url)
    assert cached_metadata.releases["0.1.0"].python_version == "3.8.0"


class _FakeResponse:
    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def raise_for_status(self):
        pass


def _metadata_copy():
    return json.loads(json.dumps(FAKE_METADATA))


def _mock_metadata_downloads(monkeypatch, payloads):
    calls = []

    def fake_get(url):
        calls.append(url)
        payload = payloads[min(len(calls) - 1, len(payloads) - 1)]
        return _FakeResponse(json.dumps(payload).encode())

    monkeypatch.setattr(requests, "get", fake_get)
    return calls


def test_load_cross_build_env_metadata_refreshes_stale_cache(tmp_path, monkeypatch):
    _patch_metadata_cache_dir(monkeypatch, tmp_path)
    first = _metadata_copy()
    second = _metadata_copy()
    second["releases"]["0.1.0"]["python_version"] = "3.12.0"
    calls = _mock_metadata_downloads(monkeypatch, [first, second])
    url = "https://example.com/metadata.json"

    load_cross_build_env_metadata.cache_clear()
    metadata = load_cross_build_env_metadata(url)
    assert metadata.releases["0.1.0"].python_version == "3.8.0"
    assert len(calls) == 1

    load_cross_build_env_metadata.cache_clear()
    cached_metadata = load_cross_build_env_metadata(url)
    assert cached_metadata.releases["0.1.0"].python_version == "3.8.0"
    assert len(calls) == 1

    cache_file = cross_build_env_metadata_cache_file(url)
    os.utime(cache_file, (0, 0))

    load_cross_build_env_metadata.cache_clear()
    refreshed_metadata = load_cross_build_env_metadata(url)
    assert refreshed_metadata.releases["0.1.0"].python_version == "3.12.0"
    assert len(calls) == 2


def test_refresh_cross_build_env_metadata_updates_cache(tmp_path, monkeypatch):
    _patch_metadata_cache_dir(monkeypatch, tmp_path)
    first = _metadata_copy()
    second = _metadata_copy()
    second["releases"]["0.1.0"]["python_version"] = "3.12.0"
    calls = _mock_metadata_downloads(monkeypatch, [first, second])
    url = "https://example.com/metadata.json"

    load_cross_build_env_metadata.cache_clear()
    metadata = load_cross_build_env_metadata(url)
    assert metadata.releases["0.1.0"].python_version == "3.8.0"

    refreshed_metadata = refresh_cross_build_env_metadata(url)
    assert refreshed_metadata.releases["0.1.0"].python_version == "3.12.0"
    assert len(calls) == 2

    load_cross_build_env_metadata.cache_clear()
    cached_metadata = load_cross_build_env_metadata(url)
    assert cached_metadata.releases["0.1.0"].python_version == "3.12.0"
    assert len(calls) == 2


def test_refresh_cross_build_env_metadata_rejects_local_file(tmp_path):
    with pytest.raises(ValueError, match="Only remote metadata URLs"):
        refresh_cross_build_env_metadata(str(tmp_path / "metadata.json"))
