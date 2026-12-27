"""Explicit application composition. No CLI/network switch or fallback."""
import stat
from dataclasses import dataclass
from pathlib import Path

if "." in __package__:
    from .. import thinker
else:
    import thinker

from .contracts import MemoryUnavailable
from .sqlite_port import SqliteMemoryPort


def _identity(path):
    try:
        info = path.lstat()
        if path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode):
            return ("sqlite-v1", str(path), info.st_dev, info.st_ino)
    except (OSError, RuntimeError):
        pass
    raise MemoryUnavailable()


@dataclass(frozen=True, repr=False)
class _Binding:
    path: Path
    identity: tuple

    def open(self, owner, scope):
        # Recheck before each operation. The directory remains host-trusted.
        if _identity(self.path) != self.identity:
            raise MemoryUnavailable()
        return SqliteMemoryPort(self.path, owner, scope)


def build_reader(directory, owner, settings, models, *, database):
    """Host-only. Bind a separate existing read source before starting workers."""
    if not isinstance(settings, dict) or settings.get("enabled") is not True:
        return None
    if settings.get("reflection"):
        raise ValueError("reflection authority unavailable")
    try:
        path = Path(database).resolve(strict=True)
    except (TypeError, OSError, RuntimeError, ValueError):
        raise MemoryUnavailable() from None
    archive = Path(directory).resolve() / "thinker.db"
    if path.parent == archive.parent and (path == archive or path.name.startswith("thinker.db-")):
        raise MemoryUnavailable()
    if archive.exists() and archive.samefile(path):
        raise MemoryUnavailable()
    binding = _Binding(path, _identity(path))
    app = thinker.build(directory, owner, settings, models)
    if app is not None:
        app._memory = binding
    return app
