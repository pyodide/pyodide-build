import hashlib
import json
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any

import cattrs
import platformdirs
from attrs import asdict, define, field
from packaging.version import Version

DEFAULT_CROSS_BUILD_ENV_METADATA_URL = (
    "https://pyodide.github.io/pyodide/api/v2/pyodide-cross-build-environments.json"
)
NIGHTLY_CROSS_BUILD_ENV_METADATA_URL = (
    "https://pyodide.github.io/pyodide-build-environment-nightly/api/v2/release.json"
)
NIGHTLY_DEBUG_CROSS_BUILD_ENV_METADATA_URL = (
    "https://pyodide.github.io/pyodide-build-environment-nightly/api/v2/debug.json"
)
STABLE_DEBUG_CROSS_BUILD_ENV_METADATA_URL = (
    "https://pyodide.github.io/pyodide/api/v2/debug.json"
)
CROSS_BUILD_ENV_METADATA_URL_ENV_VAR = "PYODIDE_CROSS_BUILD_ENV_METADATA_URL"
DEFAULT_CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_SECONDS = 72 * 60 * 60
CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_ENV_VAR = (
    "PYODIDE_CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_SECONDS"
)


@define
class CrossBuildEnvReleaseSpec:
    # The version of the Pyodide
    version: str
    # The URL to the cross-build environment tarball
    url: str
    # The version of the Python interpreter
    python_version: str
    # The version of the Emscripten SDK
    emscripten_version: str
    # The SHA256 hash of the cross-build environment tarball
    sha256: str | None = None
    # The UTC timestamp when the release was published on GitHub (ISO 8601)
    published_at: str = ""
    # Minimum and maximum pyodide-build versions that are compatible with this release
    min_pyodide_build_version: str | None = None
    max_pyodide_build_version: str | None = None

    @property
    def python_version_tuple(self) -> tuple[int, int, int]:
        v = Version(self.python_version)
        return (v.major, v.minor, v.micro)

    @property
    def emscripten_version_tuple(self) -> tuple[int, int, int]:
        v = Version(self.emscripten_version)
        return (v.major, v.minor, v.micro)

    def is_compatible(
        self,
        python_version: str | None = None,
        emscripten_version: str | None = None,
        pyodide_build_version: str | None = None,
    ) -> bool:
        """
        Check if the release is compatible with the given params

        Parameters
        ----------
        python_version
            The version of the Python interpreter. If None, it is not checked
        emscripten_version
            The version of the Emscripten SDK. If None, it is not checked
        pyodide_build_version
            The version of the pyodide-build. If None, it is not checked

        Returns
        -------
        bool
            True if the release is compatible with the given params, False otherwise
        """
        if python_version is not None:
            major, minor, _ = self.python_version_tuple
            v = Version(python_version)
            if major != v.major or minor != v.minor:
                return False

        if (
            emscripten_version is not None
            and self.emscripten_version != emscripten_version
        ):
            # TODO: relax the emscripten version check
            return False

        if pyodide_build_version is not None:
            if self.min_pyodide_build_version is not None:
                if Version(pyodide_build_version) < Version(
                    self.min_pyodide_build_version
                ):
                    return False
            if self.max_pyodide_build_version is not None:
                if Version(pyodide_build_version) > Version(
                    self.max_pyodide_build_version
                ):
                    return False

        return True


@define
class CrossBuildEnvMetaSpec:
    """
    The specification for the Pyodide cross-build environment metadata
    """

    releases: dict[str, CrossBuildEnvReleaseSpec] = field()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CrossBuildEnvMetaSpec":
        return _converter.structure(data, cls)

    @classmethod
    def from_json(cls, data: str) -> "CrossBuildEnvMetaSpec":
        return cls.from_dict(json.loads(data))

    def to_dict(self) -> dict[str, Any]:
        # ``None`` valued fields are omitted (mirrors pydantic's
        # ``model_dump(exclude_none=True)``) so that optional release fields such
        # as ``max_pyodide_build_version`` are left out of the serialized output.
        return asdict(self, filter=lambda _attr, value: value is not None)

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def list_compatible_releases(
        self,
        python_version: str | None = None,
        emscripten_version: str | None = None,
        pyodide_build_version: str | None = None,
    ) -> list[CrossBuildEnvReleaseSpec]:
        """
        Get the list of compatible releases

        Parameters
        ----------
        python_version
            The version of the Python interpreter. If None, it is not checked
        emscripten_version
            The version of the Emscripten SDK. If None, it is not checked
        pyodide_build_version
            The version of the pyodide-build. If None, it is not checked

        Returns
        -------
        The list of compatible releases, sorted by version number in descending order (latest first)
        """

        return sorted(
            [
                release
                for release in self.releases.values()
                if release.is_compatible(
                    python_version, emscripten_version, pyodide_build_version
                )
            ],
            key=lambda r: Version(r.version),
            reverse=True,
        )

    def get_latest_compatible_release(
        self,
        python_version: str | None = None,
        emscripten_version: str | None = None,
        pyodide_build_version: str | None = None,
    ) -> CrossBuildEnvReleaseSpec | None:
        """
        Get the latest compatible release

        Parameters
        ----------
        python_version
            The version of the Python interpreter. If None, it is not checked
        emscripten_version
            The version of the Emscripten SDK. If None, it is not checked
        pyodide_build_version
            The version of the pyodide-build. If None, it is not checked

        Returns
        -------
        The latest compatible release, or None if no compatible release is found
        """
        compatible_releases = self.list_compatible_releases(
            python_version, emscripten_version, pyodide_build_version
        )
        if not compatible_releases:
            return None

        return compatible_releases[0]

    def get_release(
        self,
        version: str,
    ) -> CrossBuildEnvReleaseSpec:
        """
        Get the release with the given version

        Parameters
        ----------
        version
            The version of the release

        Returns
        -------
        CrossBuildEnvReleaseSpec
            The release with the given version
        """
        if version not in self.releases:
            raise KeyError(f"Cannot find a version {version}")

        return self.releases[version]


_converter = cattrs.Converter(detailed_validation=False)


@contextmanager
def _suppress_urllib3_logging():
    """
    Temporarily suppresses urllib3 logging for internal use.
    """
    logger = logging.getLogger("urllib3")
    original_level = logger.level
    logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        logger.setLevel(original_level)


def cross_build_env_metadata_url() -> str:
    """
    Get the URL to the Pyodide cross-build environment metadata

    Returns
    -------
    str
        The URL to the Pyodide cross-build environment metadata
    """

    # The default URL can be overridden by the PYODIDE_CROSS_BUILD_ENV_METADATA_URL environment variable
    # This has two purposes:
    # 1. When running tests, we can set this variable to use a local metadata file
    # 2. If we change the URL for the metadata file, people can set this variable to use the new URL

    url = os.environ.get(
        key=CROSS_BUILD_ENV_METADATA_URL_ENV_VAR,
        default=DEFAULT_CROSS_BUILD_ENV_METADATA_URL,
    )

    return url


def cross_build_env_metadata_cache_max_age() -> int:
    """
    Get the maximum age of cached cross-build environment metadata in seconds.
    """
    return int(
        os.environ.get(
            CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_ENV_VAR,
            DEFAULT_CROSS_BUILD_ENV_METADATA_CACHE_MAX_AGE_SECONDS,
        )
    )


def cross_build_env_metadata_cache_file(url: str) -> Path:
    """
    Get the cache file used for a cross-build environment metadata URL.
    """
    digest = hashlib.sha256(url.encode()).hexdigest()
    return (
        Path(platformdirs.user_cache_dir("pyodide-build"))
        / "xbuildenv-metadata"
        / f"{digest}.json"
    )


def _write_metadata_cache(cache_file: Path, content: bytes) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    temporary_file: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=cache_file.parent,
            prefix=f".{cache_file.name}.",
            delete=False,
        ) as f:
            temporary_file = Path(f.name)
            f.write(content)
        os.replace(temporary_file, cache_file)
    finally:
        if temporary_file is not None:
            temporary_file.unlink(missing_ok=True)


def _download_cross_build_env_metadata(url: str, cache_file: Path) -> bytes:
    import requests

    with _suppress_urllib3_logging():
        with requests.get(url) as response:
            response.raise_for_status()
            content = response.content

    _write_metadata_cache(cache_file, content)
    return content


def _load_remote_cross_build_env_metadata(url: str) -> CrossBuildEnvMetaSpec:
    cache_file = cross_build_env_metadata_cache_file(url)
    max_age = cross_build_env_metadata_cache_max_age()

    cached_content = None
    try:
        if time.time() - cache_file.stat().st_mtime <= max_age:
            cached_content = cache_file.read_bytes()
    except OSError:
        pass

    if cached_content is not None:
        try:
            return CrossBuildEnvMetaSpec.from_dict(json.loads(cached_content))
        except Exception:
            # A corrupted cache should not prevent re-downloading the metadata.
            pass

    content = _download_cross_build_env_metadata(url, cache_file)
    return CrossBuildEnvMetaSpec.from_dict(json.loads(content))


def refresh_cross_build_env_metadata(url: str) -> CrossBuildEnvMetaSpec:
    """
    Re-download remote cross-build environment metadata and update its cache.
    """
    if not url.startswith("http"):
        raise ValueError("Only remote metadata URLs can be refreshed")

    load_cross_build_env_metadata.cache_clear()
    cache_file = cross_build_env_metadata_cache_file(url)
    _download_cross_build_env_metadata(url, cache_file)
    return load_cross_build_env_metadata(url)


@cache
def load_cross_build_env_metadata(url_or_filename: str) -> CrossBuildEnvMetaSpec:
    """
    Load the Pyodide cross-build environment metadata from the given URL or filename

    Returns
    -------
    CrossBuildEnvMetaSpec
        The Pyodide cross-build environment metadata
    """
    if url_or_filename.startswith("http"):
        return _load_remote_cross_build_env_metadata(url_or_filename)

    with open(url_or_filename) as f:
        return CrossBuildEnvMetaSpec.from_dict(json.load(f))
