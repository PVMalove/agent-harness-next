"""Reader of a small `key = value` settings text."""


class SettingsError(ValueError):
    """The settings text has a malformed line."""


def parse_settings(text: str) -> dict[str, str]:
    """Return the settings; blank lines and lines that start with # are skipped."""
    settings: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not key.strip():
            raise SettingsError(f"line {number}: expected key = value")
        settings[key.strip()] = value.strip()
    return settings


def require(settings: dict[str, str], key: str) -> str:
    """Return a setting that must be present and not empty."""
    value = settings.get(key, "")
    if not value:
        raise SettingsError(f"setting {key} is required")
    return value
