"""Read-only conversion of source dates to matplotlib day coordinates."""

from datetime import datetime, timedelta, timezone
import math

from matplotlib.dates import date2num


def date_coordinate(value, encoding="iso") -> float:
    try:
        if encoding in {"excel1900", "excel1904"}:
            serial = float(value)
            if not math.isfinite(serial):
                return float("nan")
            if encoding == "excel1900":
                if 60 <= serial < 61:
                    return float("nan")  # Excel's fictitious 1900-02-29.
                base = datetime(1899, 12, 31) if serial < 60 else datetime(1899, 12, 30)
            else:
                base = datetime(1904, 1, 1)
            parsed = base + timedelta(days=serial)
        else:
            if not isinstance(value, str):
                return float("nan")
            parsed = datetime.fromisoformat(value.strip().replace("/", "-").replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return float(date2num(parsed))
    except (ValueError, TypeError, OverflowError):
        return float("nan")
