"""Copy a project template into a directory, rendering `{{placeholders}}`."""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = "__PACKAGE__"
SKIP_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def render(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def template_files(template: Path) -> list[Path]:
    """Template files as paths relative to the template root, sorted."""
    return sorted(
        path.relative_to(template)
        for path in template.rglob("*")
        if path.is_file() and not SKIP_NAMES.intersection(path.parts)
    )


def target_name(relative: Path, values: dict[str, str]) -> Path:
    return Path(*(values["package"] if part == PACKAGE_DIR else part for part in relative.parts))


def render_file(source: Path, values: dict[str, str]) -> bytes:
    data = source.read_bytes()
    try:
        return render(data.decode(), values).encode()
    except UnicodeDecodeError:
        return data


def copy_template(template: Path, dest: Path, values: dict[str, str]) -> list[Path]:
    """Render the whole template into `dest`; return the created paths (relative to dest)."""
    created = []
    for relative in template_files(template):
        target = dest / target_name(relative, values)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(render_file(template / relative, values))
        target.chmod(template.joinpath(relative).stat().st_mode & 0o777)
        created.append(target.relative_to(dest))
    return created
