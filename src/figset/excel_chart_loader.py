"""JSON loading utilities for Excel chart extracts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ChartJsonError(ValueError):
    """Raised when an Excel chart JSON file cannot be loaded."""


def load_chart_json(path: str | Path) -> dict[str, Any]:
    """Load an Excel chart JSON file as a dictionary.

    Args:
        path: Path to a JSON file produced by the Excel chart extractor.

    Returns:
        Parsed JSON data.

    Raises:
        ChartJsonError: If the file is missing, invalid, or not a JSON object.
    """

    json_path = Path(path)
    try:
        with json_path.open("r", encoding="utf-8-sig") as file:
            data = json.load(file)
    except FileNotFoundError as exc:
        raise ChartJsonError(f"JSON file was not found: {json_path}") from exc
    except json.JSONDecodeError as exc:
        raise ChartJsonError(f"Invalid JSON: {exc}") from exc
    except OSError as exc:
        raise ChartJsonError(f"Could not read JSON file: {exc}") from exc

    if not isinstance(data, dict):
        raise ChartJsonError("Top-level JSON value must be an object.")
    return data
