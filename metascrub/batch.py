from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from metascrub.cleaner import clean_image, get_format
from metascrub.injector import (
    make_custom_exif_blob,
    make_design_exif_blob,
    make_organic_exif_blob,
)


BATCH_ACTIONS = ("clean", "organic", "custom", "design")


@dataclass
class BatchResult:
    source: Path
    output: Path | None
    ok: bool
    error: str | None = None


def make_output_path(output_dir: Path, source: Path) -> Path:
    """Return ``<stem>_output<suffix>``, adding ``_1``, ``_2``, ... if taken."""
    base = f"{source.stem}_output"
    suffix = source.suffix
    candidate = output_dir / f"{base}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = output_dir / f"{base}_{counter}{suffix}"
        counter += 1
    return candidate


def _image_dimensions(path: Path) -> tuple[int | None, int | None]:
    try:
        from PIL import Image
        with Image.open(path) as img:
            return img.size
    except Exception:
        return None, None


def _build_exif_blob(action: str, source: Path, custom_params: dict | None) -> bytes | None:
    if action == "clean":
        return None

    width, height = _image_dimensions(source)

    if action == "organic":
        return make_organic_exif_blob(width, height)
    if action == "design":
        return make_design_exif_blob(width, height)
    if action == "custom":
        params = dict(custom_params or {})
        params.pop("width", None)
        params.pop("height", None)
        return make_custom_exif_blob(width=width, height=height, **params)

    raise ValueError(f"Unknown batch action: {action}")


def process_file(
    source: Path,
    output_dir: Path,
    action: str,
    custom_params: dict | None = None,
) -> BatchResult:
    """Clean/process a single image and write it to ``output_dir``."""
    source = Path(source)
    output_dir = Path(output_dir)

    try:
        if action not in BATCH_ACTIONS:
            raise ValueError(f"Unknown batch action: {action}")

        fmt = get_format(source)
        if not fmt:
            raise ValueError(f"Unsupported file type: {source.suffix}")

        exif_blob = _build_exif_blob(action, source, custom_params)
        data = source.read_bytes()
        cleaned = clean_image(data, fmt, exif_blob=exif_blob)

        output_dir.mkdir(parents=True, exist_ok=True)
        out_path = make_output_path(output_dir, source)
        out_path.write_bytes(cleaned)

        return BatchResult(source=source, output=out_path, ok=True)
    except Exception as e:
        return BatchResult(source=source, output=None, ok=False, error=str(e))


def process_batch(
    files: list[Path],
    output_dir: Path,
    action: str,
    custom_params: dict | None = None,
    on_progress: Callable[[int, int, BatchResult], None] | None = None,
) -> list[BatchResult]:
    """Process all ``files`` and save every result into ``output_dir``.

    A failure on one file does not stop the remaining files.
    """
    if action not in BATCH_ACTIONS:
        raise ValueError(f"Unknown batch action: {action}")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    results: list[BatchResult] = []
    total = len(files)
    for index, source in enumerate(files, 1):
        result = process_file(source, output_dir, action, custom_params=custom_params)
        results.append(result)
        if on_progress is not None:
            on_progress(index, total, result)

    return results
