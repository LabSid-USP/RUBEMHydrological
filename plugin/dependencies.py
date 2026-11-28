"""Pure-Python packages the QGIS interpreter does not ship.

PCRaster stays a native library of the QGIS environment. Pydantic is the
schema library the RUBEM submodule already requires (``pydantic>=2.11,<3``);
``humanize>=4`` and ``python-dateutil>=2`` are its other pure-Python
requirements. When pydantic is missing, the plugin can install those packages
into an isolated virtual environment after the user agrees. The environment
is created with the interpreter from ``resolve_host_python`` (``sys.executable``
can be QGIS itself), never by assuming the host executable is Python. The
install is ``python -m pip``
with a fixed argument list, and its output is kept on the logger
``rubem_hydrological.dependencies``.
"""

from __future__ import annotations

import importlib
import logging
import os
import subprocess
import sys
import sysconfig
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as distribution_version
from pathlib import Path

try:
    from .engine import resolve_host_python
except ImportError:
    from engine import resolve_host_python

PYDANTIC_REQUIREMENT = "pydantic>=2.11,<3"
HUMANIZE_REQUIREMENT = "humanize>=4"
DATEUTIL_REQUIREMENT = "python-dateutil>=2"
ISOLATED_REQUIREMENTS = (
    PYDANTIC_REQUIREMENT,
    HUMANIZE_REQUIREMENT,
    DATEUTIL_REQUIREMENT,
)
_LOGGER = logging.getLogger("rubem_hydrological.dependencies")


class PydanticUnavailable(ImportError):
    """Pydantic is missing or older than the submodule requires."""


def ensure_pydantic(*, install: bool = False) -> None:
    """Import a new enough Pydantic, optionally installing it first.

    An environment created earlier is put on ``sys.path`` before the import.
    A Pydantic that is already imported and outside :data:`PYDANTIC_REQUIREMENT`
    is not replaced: Python will keep serving the cached module.

    :param install: When true and no compatible package can be imported, create
        the isolated environment and install :data:`PYDANTIC_REQUIREMENT`.
    :raises PydanticUnavailable: The package is missing, cannot be imported
        cleanly, or an incompatible copy is already loaded.
    :raises RuntimeError: The install was requested and pip failed, or the
        installed packages still cannot be imported.
    """
    if _cached_pydantic_status() == "ok":
        _require_or_install_extras(install=install)
        return
    if _cached_pydantic_status() == "incompatible":
        raise PydanticUnavailable(
            "This interpreter already loaded Pydantic "
            f"{_loaded_version()}, which is outside {PYDANTIC_REQUIREMENT}. "
            "Restart QGIS with a compatible installation. "
            "This plugin will not replace a package that is already imported."
        )
    _activate_existing_environment()
    found = _distribution_version()
    import_error: ImportError | None = None
    if found and pydantic_version_is_supported(found):
        try:
            import pydantic  # noqa: F401
        except ImportError as exc:
            _clear_pydantic_modules()
            import_error = exc
        else:
            _require_or_install_extras(install=install)
            return
    if not install:
        if import_error is not None:
            raise PydanticUnavailable(
                f"Pydantic {found} was found, but importing it failed "
                f"({import_error}). The plugin can install or repair it "
                "into an isolated environment."
            ) from import_error
        raise PydanticUnavailable(
            "Pydantic "
            f"{PYDANTIC_REQUIREMENT} is not available to this QGIS Python. "
            "It is the schema library of the RUBEM submodule. "
            "The plugin can install it into an isolated environment."
        )
    _install_pydantic(reinstall=import_error is not None)
    _activate_existing_environment()
    importlib.invalidate_caches()
    if "pydantic" in sys.modules and _cached_pydantic_status() != "ok":
        raise PydanticUnavailable(
            f"Installed {PYDANTIC_REQUIREMENT}, but this process already "
            "imported another Pydantic. Restart QGIS and open the project again."
        )
    try:
        import pydantic
    except ImportError as exc:
        _clear_pydantic_modules()
        candidates = ", ".join(
            str(path) for path in _site_packages_dirs(dependency_environment())
        )
        raise RuntimeError(
            f"Installed {', '.join(ISOLATED_REQUIREMENTS)} into "
            f"{dependency_environment()}, but importing pydantic failed "
            f"({exc}). Checked site-packages: {candidates}."
        ) from exc

    if not pydantic_version_is_supported(pydantic.__version__):
        raise PydanticUnavailable(
            f"Installed {PYDANTIC_REQUIREMENT}, but imported "
            f"{pydantic.__version__}. Restart QGIS and open the project again."
        )
    still_missing = _pure_python_modules_missing()
    if still_missing:
        raise RuntimeError(
            "Installed "
            + ", ".join(ISOLATED_REQUIREMENTS)
            + f" but still missing: {', '.join(still_missing)}"
        )


def _pure_python_modules_missing() -> list[str]:
    """Return import names still missing after activating the isolated env."""
    import importlib.util

    missing: list[str] = []
    for module_name in ("humanize", "dateutil"):
        try:
            found = importlib.util.find_spec(module_name) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(module_name)
    return missing


def _require_or_install_extras(*, install: bool) -> None:
    """Ensure humanize/dateutil are importable once Pydantic itself is usable.

    Save and open call ``ensure_pydantic()`` without ``install=True``. When
    Pydantic is already present but the extras are not, raise
    :class:`PydanticUnavailable` so the dialog can offer the same isolated
    install path that Run otherwise never reaches.
    """
    _activate_existing_environment()
    missing = _pure_python_modules_missing()
    if not missing:
        return
    if install:
        _ensure_isolated_extras()
        return
    labels = ", ".join(
        "python-dateutil" if name == "dateutil" else name for name in missing
    )
    raise PydanticUnavailable(
        "RUBEM also needs "
        f"{labels}. The plugin can install {', '.join(ISOLATED_REQUIREMENTS)} "
        "into an isolated environment."
    )


def _ensure_isolated_extras() -> None:
    """Install humanize/dateutil when Pydantic is already present but they are not."""
    _activate_existing_environment()
    if not _pure_python_modules_missing():
        return
    _install_pydantic()
    _activate_existing_environment()
    still_missing = _pure_python_modules_missing()
    if still_missing:
        raise RuntimeError(
            "Installed "
            + ", ".join(ISOLATED_REQUIREMENTS)
            + f" but still missing: {', '.join(still_missing)}"
        )


def dependency_environment() -> Path:
    """Directory of the isolated environment for pure-Python packages.

    ``RUBEM_HYDROLOGICAL_PYTHON_DEPS`` overrides the default under the user
    data directory. The repository tree is not a place for an installed
    environment.
    """
    override = os.environ.get("RUBEM_HYDROLOGICAL_PYTHON_DEPS", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".local" / "share" / "rubem-hydrological" / "python-deps"


def pydantic_version_is_supported(version: str) -> bool:
    """Return whether ``version`` is inside ``>=2.11,<3``."""
    numbers: list[int] = []
    for piece in version.split("."):
        digits = ""
        for character in piece:
            if not character.isdigit():
                break
            digits += character
        if not digits:
            break
        numbers.append(int(digits))
    while len(numbers) < 3:
        numbers.append(0)
    major, minor, patch = numbers[:3]
    return (major, minor, patch) >= (2, 11, 0) and major < 3


def _loaded_version() -> str | None:
    module = sys.modules.get("pydantic")
    if module is None:
        return None
    return getattr(module, "__version__", None)


def _cached_pydantic_status() -> str:
    """Classify the Pydantic module only if it is already imported."""
    version = _loaded_version()
    if version is None:
        return "missing"
    if pydantic_version_is_supported(version):
        return "ok"
    return "incompatible"


def _distribution_version() -> str | None:
    """Return the installed Pydantic version without importing the module."""
    try:
        return distribution_version("pydantic")
    except PackageNotFoundError:
        return None


def _clear_pydantic_modules() -> None:
    """Remove partially imported ``pydantic`` / ``pydantic_core`` modules."""
    for name in list(sys.modules):
        if (
            name == "pydantic"
            or name.startswith("pydantic.")
            or name == "pydantic_core"
            or name.startswith("pydantic_core.")
        ):
            sys.modules.pop(name, None)


def _activate_existing_environment() -> list[Path]:
    """Add an already-created dependency environment's site-packages to ``sys.path``.

    Python 3.15+ on multilib POSIX systems (such as Fedora where
    ``sys.platlibdir == 'lib64'``) creates separate ``platlib`` (``lib64``) and
    ``purelib`` (``lib``) directories instead of symlinking ``lib64 -> lib``.
    Both directories are activated (``platlib`` first) and deduplicated by
    resolved path so earlier symlinked environments are not added twice.

    :returns: Newly inserted site-packages directories in ``sys.path`` order.
    """
    existing_resolved: set[str] = set()
    for entry in sys.path:
        if not entry:
            continue
        try:
            existing_resolved.add(str(Path(entry).resolve()))
        except OSError:
            existing_resolved.add(entry)

    to_insert: list[Path] = []
    seen_resolved: set[str] = set(existing_resolved)
    for site_dir in _site_packages_dirs(dependency_environment()):
        if not site_dir.is_dir():
            continue
        try:
            resolved = str(site_dir.resolve())
        except OSError:
            resolved = str(site_dir)
        if resolved in seen_resolved:
            continue
        seen_resolved.add(resolved)
        to_insert.append(site_dir)

    for site_dir in reversed(to_insert):
        sys.path.insert(0, str(site_dir))
    if to_insert:
        importlib.invalidate_caches()
    return to_insert


def _venv_needs_recreate(destination: Path, python: Path) -> bool:
    """Return whether ``destination`` must be created or cleared before install."""
    if not python.is_file():
        return True
    cfg = destination / "pyvenv.cfg"
    if not cfg.is_file():
        return False
    expected = f"{sys.version_info.major}.{sys.version_info.minor}"
    try:
        content = cfg.read_text(encoding="utf-8")
    except OSError:
        return True
    for line in content.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        if key.strip().lower() not in ("version", "version_info"):
            continue
        parts = value.strip().split(".")
        if (
            len(parts) >= 2
            and parts[0].isdigit()
            and parts[1].isdigit()
            and f"{parts[0]}.{parts[1]}" != expected
        ):
            return True
    return False


def _install_pydantic(*, reinstall: bool = False) -> None:
    """Create the isolated venv if needed and install pure-Python requirements."""
    destination = dependency_environment()
    python = _venv_python(destination)
    _LOGGER.info("Installing %s into %s", ", ".join(ISOLATED_REQUIREMENTS), destination)
    if _venv_needs_recreate(destination, python):
        host_python = resolve_host_python()
        if host_python is None:
            raise RuntimeError(
                "Could not find a Python interpreter to create the "
                f"dependency environment at {destination}: sys.executable "
                f"is {sys.executable!r} and no Python interpreter was found "
                "under the interpreter prefixes or beside it."
            )
        venv_command = [str(host_python), "-m", "venv"]
        if destination.exists():
            venv_command.append("--clear")
        venv_command.append(str(destination))
        _run(venv_command)
    pip_command = [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
    ]
    if reinstall:
        pip_command.append("--force-reinstall")
    pip_command.extend(ISOLATED_REQUIREMENTS)
    _run(pip_command)
    _activate_existing_environment()
    importlib.invalidate_caches()


def _venv_python(destination: Path) -> Path:
    if sys.platform == "win32":
        return destination / "Scripts" / "python.exe"
    return destination / "bin" / "python"


def _site_packages_dirs(destination: Path) -> list[Path]:
    """Return candidate ``site-packages`` directories (``platlib`` before ``purelib``)."""
    if sys.platform == "win32":
        return [destination / "Lib" / "site-packages"]
    abiflags = str(getattr(sys, "abiflags", ""))
    abi_thread = "t" if "t" in abiflags else ""
    py_short = f"{sys.version_info.major}.{sys.version_info.minor}"
    version = f"python{py_short}{abi_thread}"
    platlibdir = str(getattr(sys, "platlibdir", "lib") or "lib")

    candidates: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        raw = str(path)
        if raw not in seen:
            seen.add(raw)
            candidates.append(path)

    try:
        paths = sysconfig.get_paths(
            "venv",
            vars={
                "base": str(destination),
                "platbase": str(destination),
                "platlibdir": platlibdir,
                "py_version_short": py_short,
                "abi_thread": abi_thread,
            },
        )
    except KeyError:
        paths = {}
    for key in ("platlib", "purelib"):
        raw_path = paths.get(key)
        if raw_path:
            add(Path(raw_path))

    libdirs: list[str] = [platlibdir]
    if sys.platform != "darwin":
        libdirs.append("lib64")
    libdirs.append("lib")
    for libdir in libdirs:
        add(destination / libdir / version / "site-packages")
    return candidates


def _run(command: list[str]) -> None:
    completed = subprocess.run(
        command, check=False, capture_output=True, text=True, timeout=300
    )
    if completed.stdout:
        _LOGGER.info(completed.stdout.rstrip())
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"{' '.join(command)} failed: {detail}")
