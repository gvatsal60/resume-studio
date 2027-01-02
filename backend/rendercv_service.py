"""RenderCV integration: turn structured resume data into a PDF."""

from __future__ import annotations

import logging
import pathlib
import re
import shutil
import tempfile

from rendercv.cli.render_command.run_rendercv import build_rendercv_dictionary_and_model
from rendercv.exception import (  # pyright: ignore[reportMissingImports]
    RenderCVUserValidationError,
)
from rendercv.renderer.pdf_png import generate_pdf
from rendercv.renderer.typst import generate_typst
from ruamel.yaml import YAML, compat
from typst import TypstError

logger = logging.getLogger(__name__)

GENERIC_RENDER_ERROR = (
    "Could not render the resume. Check the design and settings values."
)
_TEMP_PATH_RE = re.compile(r"\S*rendercv-web-[^/\s`'\")]*/?(?:out/)?")
_BLOCKS = ("cv", "design", "locale", "settings")


class RenderError(Exception):
    """Raised when the resume data cannot be rendered.

    Attributes:
        errors: A list of human readable validation messages.
    """

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def _read_yaml(path: pathlib.Path) -> dict:
    from rendercv.schema.yaml_reader import read_yaml

    return read_yaml(path.read_text(encoding="utf-8"))


def get_defaults() -> dict:
    """Return the starting cv/design/locale/settings used to seed the form."""
    base = pathlib.Path(__file__).resolve().parent.parent / "src"
    defaults: dict[str, dict] = {}
    for key, filename in (
        ("cv", "resume.yaml"),
        ("design", "design.yaml"),
        ("locale", "locale.yaml"),
        ("settings", "settings.yaml"),
    ):
        data = _read_yaml(base / filename)
        # The YAML files wrap content under a single top-level key.
        defaults[key] = dict(next(iter(data.values())))
    return defaults


def get_themes() -> list[str]:
    from rendercv.schema.models.design.built_in_design import available_themes

    return list(available_themes)


def _scrub(message: str, workdir: pathlib.Path) -> str:
    """Remove server temp paths from a message shown to the client."""
    message = message.replace(f"{workdir}/out/", "").replace(f"{workdir}/", "")
    message = message.replace(str(workdir), "")
    return _TEMP_PATH_RE.sub("", message)


def _check_shape(data: dict) -> list[str]:
    """Validate the request envelope before RenderCV sees it."""
    errors = [
        f"{key}: must be an object."
        for key in _BLOCKS
        if data.get(key) is not None and not isinstance(data[key], dict)
    ]
    if errors:
        return errors
    settings = data.get("settings") or {}
    render_command = settings.get("render_command")
    if render_command is not None and not isinstance(render_command, dict):
        errors.append("settings.render_command: must be an object.")
    themes = get_themes()
    theme = (data.get("design") or {}).get("theme")
    choices = ", ".join(themes)
    if theme is None:
        errors.append(f"design.theme: is required. Available themes: {choices}.")
    elif not isinstance(theme, str) or theme not in themes:
        errors.append(
            f"design.theme: unknown theme {str(theme)[:40]!r}. "
            f"Available themes: {choices}."
        )
    return errors


def render_cv(data: dict) -> bytes:
    """Build a RenderCV model and compile it to PDF bytes.

    Args:
        data: A dict with ``cv``, ``design``, ``locale`` and ``settings`` keys.
            Each value is the inner content of the corresponding YAML block.

    Returns:
        The generated PDF as raw bytes.

    Raises:
        RenderError: If the data fails RenderCV schema validation.
    """
    shape_errors = _check_shape(data)
    if shape_errors:
        raise RenderError(shape_errors)
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="rendercv-web-"))
    try:
        cv = data.get("cv") or {}
        design = data.get("design") or {}
        locale = data.get("locale") or {}
        settings = data.get("settings") or {}

        # Compose a single YAML document rooting each block under its key.
        merged = {"cv": cv, "design": design, "settings": settings}
        # An empty locale block fails RenderCV's schema ("Unable to extract tag
        # using discriminator 'language'"); omitting it selects English.
        if locale:
            merged["locale"] = locale

        # Direct all generated artifacts into the temp work directory.
        settings.setdefault("render_command", {})
        overrides = {
            "output_folder": str(workdir / "out"),
            "dont_generate_markdown": True,
            "dont_generate_html": True,
            "dont_generate_png": True,
            "dont_generate_typst": False,
            "dont_generate_pdf": False,
        }
        for key, value in overrides.items():
            settings["render_command"][key] = value

        try:
            _, model = build_rendercv_dictionary_and_model(
                main_yaml_file=_to_yaml(merged),
                input_file_path=workdir / "resume.yaml",
            )
            typst_path = generate_typst(model)
            pdf_path = generate_pdf(model, typst_path)
        except RenderCVUserValidationError as exc:
            messages = []
            for e in exc.validation_errors:
                loc = getattr(e, "schema_location", "") or ""
                if isinstance(loc, (list, tuple)):
                    loc = ".".join(str(p) for p in loc)
                messages.append(f"{loc}: {getattr(e, 'message', '') or ''}")
            messages = messages or [str(exc)]
            raise RenderError([_scrub(m, workdir) for m in messages]) from exc
        except TypstError as exc:
            # Typst syntax errors ("unclosed label") help the user fix input.
            raise RenderError([_scrub(str(exc), workdir)]) from exc
        except Exception as exc:
            logger.exception("Unexpected error while rendering a resume")
            raise RenderError([GENERIC_RENDER_ERROR]) from exc

        if pdf_path is None or not pdf_path.exists():
            raise RenderError(["PDF generation failed unexpectedly."])
        return pdf_path.read_bytes()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _to_yaml(data: dict) -> str:
    yaml = YAML()
    yaml.default_flow_style = False
    stream = compat.StringIO()
    yaml.dump(data, stream)
    return stream.getvalue()
