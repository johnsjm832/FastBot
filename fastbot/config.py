"""Strict local configuration and source grants."""

from dataclasses import dataclass
from pathlib import Path
import tomllib


CAPTURE_VENUES = ("kraken", "binance_us")


class ConfigurationError(ValueError):
    """A configuration or permission file could not be read or validated."""


class PermissionDenied(ValueError):
    """The manifest does not grant the requested source use."""


@dataclass(frozen=True)
class OfflineConfig:
    schema_version: int
    mode: str
    execution_enabled: bool
    network_enabled: bool


@dataclass(frozen=True)
class SourcePermissions:
    schema_version: int
    synthetic_replay: bool

    def require(self, source_id: str, use: str) -> None:
        """Require an explicit grant for the requested source and use."""
        if source_id != "synthetic" or use != "replay" or not self.synthetic_replay:
            raise PermissionDenied(f"source {source_id!r} has no {use!r} grant")


def _read_v1(path: str | Path, fields: set[str]) -> dict[str, object]:
    try:
        with Path(path).open("rb") as stream:
            contents = tomllib.load(stream)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"could not read TOML file {path}: {exc}") from exc

    expected = fields | {"schema_version"}
    unknown = contents.keys() - expected
    if unknown:
        raise ConfigurationError(f"{path}: unknown settings {', '.join(sorted(unknown))}")
    missing = expected - contents.keys()
    if missing:
        raise ConfigurationError(f"{path}: missing settings {', '.join(sorted(missing))}")
    version = contents["schema_version"]
    if type(version) is not int or version != 1:
        raise ConfigurationError(f"{path}: schema_version must be the integer 1")
    return contents


def load_config(path: str | Path) -> OfflineConfig:
    """Load a configuration with offline mode and both capabilities disabled."""
    contents = _read_v1(path, {"mode", "execution_enabled", "network_enabled"})
    if contents["mode"] != "offline":
        raise ConfigurationError(f"{path}: mode must be 'offline'")
    for flag in ("execution_enabled", "network_enabled"):
        if contents[flag] is not False:
            raise ConfigurationError(f"{path}: {flag} must be false")
    return OfflineConfig(1, "offline", False, False)


def load_permissions(path: str | Path) -> SourcePermissions:
    """Load explicit local grants from the Phase F1 source permission manifest."""
    contents = _read_v1(path, {"sources"})
    sources = contents["sources"]
    if not isinstance(sources, dict):
        raise ConfigurationError(f"{path}: sources must be a table")
    unknown = sources.keys() - {"synthetic"}
    if unknown:
        raise ConfigurationError(f"{path}: unknown sources {', '.join(sorted(unknown))}")
    uses = sources.get("synthetic", [])
    if uses not in ([], ["replay"]):
        raise ConfigurationError(f"{path}: synthetic uses must be [] or ['replay']")
    return SourcePermissions(1, bool(uses))


def require_grants(path: str | Path | None, venues) -> None:
    """Require a documented public capture and retention grant for each venue."""
    if path is None:
        raise PermissionDenied("a capture permission manifest is required")
    grants = _read_v1(path, {"grants"})["grants"]
    if not isinstance(grants, dict) or grants.keys() - set(CAPTURE_VENUES):
        raise ConfigurationError("invalid capture grants")
    for venue in venues:
        reference = grants.get(venue)
        if not isinstance(reference, str) or not reference.strip():
            raise PermissionDenied(f"{venue}: missing authorization for capture and local retention")
