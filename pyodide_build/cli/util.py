from pathlib import Path

import click

from pyodide_build import build_env


def resolve_recipe_dir(recipe_dir: str | None) -> Path:
    """Validate the CLI recipe directory before installing any build tools."""
    if recipe_dir:
        path = Path(recipe_dir).expanduser().resolve()
    else:
        cwd = Path.cwd()
        path = (build_env.search_pyodide_root(cwd) or cwd) / "packages"

    if not path.is_dir():
        raise click.BadParameter(
            f"{path} is not an existing directory", param_hint="--recipe-dir"
        )
    return path
