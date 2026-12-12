"""envdrift: catch environment-variable drift before it breaks a deploy."""

__version__ = "0.2.0"

from .core import Report, build_report, parse_dotenv, scan_source  # noqa: E402

__all__ = ["Report", "build_report", "parse_dotenv", "scan_source", "__version__"]
