"""The model comes from the submodule, not from an executable path."""

from __future__ import annotations

from pathlib import Path

import pytest

from plugin.engine import (
    PCRASTER_TOOLS_ID,
    PCRASTER_TOOLS_URL,
    assert_pcraster_tools,
    assert_ready,
    configure_spawn_executable,
    ensure_submodule_on_path,
    pcraster_tools_message,
    resolve_host_python,
    submodule_path,
)


@pytest.mark.unit
def test_already_imported_old_pydantic_is_not_replaced(monkeypatch) -> None:
    """An incompatible module already in memory is not hidden by another install."""
    import sys
    import types

    from plugin.dependencies import PydanticUnavailable, ensure_pydantic

    original = sys.modules.get("pydantic")
    fake = types.ModuleType("pydantic")
    fake.__version__ = "2.10.0"
    sys.modules["pydantic"] = fake

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("pip must not run when Pydantic is already imported")

    monkeypatch.setattr("plugin.dependencies.subprocess.run", fail_if_called)
    try:
        with pytest.raises(PydanticUnavailable, match="already loaded"):
            ensure_pydantic(install=True)
    finally:
        if original is None:
            sys.modules.pop("pydantic", None)
        else:
            sys.modules["pydantic"] = original


@pytest.mark.unit
def test_pydantic_requirement_rejects_version_3() -> None:
    """The upper bound is exclusive, matching the submodule pin."""
    from plugin.dependencies import pydantic_version_is_supported

    assert pydantic_version_is_supported("2.11.0")
    assert pydantic_version_is_supported("2.14.1")
    assert not pydantic_version_is_supported("2.10.9")
    assert not pydantic_version_is_supported("3.0.0")


@pytest.mark.unit
def test_archive_uses_one_root_and_keeps_runtime_files() -> None:
    """The zip layout matches the directory QGIS imports."""
    from scripts.build_plugin import ARCHIVE_ROOT, archive_member, iter_plugin_files

    root = Path(__file__).resolve().parents[2]
    assert archive_member(root, root / "metadata.txt") == f"{ARCHIVE_ROOT}/metadata.txt"
    assert (
        archive_member(root, root / "plugin" / "engine.py")
        == f"{ARCHIVE_ROOT}/plugin/engine.py"
    )
    names = {archive_member(root, path) for path in iter_plugin_files(root)}
    assert f"{ARCHIVE_ROOT}/plugin/gui/generated/resources.rcc" in names
    assert f"{ARCHIVE_ROOT}/external/rubem-model/rubem/api.py" in names
    assert f"{ARCHIVE_ROOT}/external/rubem-model/rubem/appsettings.json" in names
    assert f"{ARCHIVE_ROOT}/i18n/RUBEMHydrological_en_US.qm" in names
    assert f"{ARCHIVE_ROOT}/i18n/RUBEMHydrological_pt_BR.qm" in names
    assert f"{ARCHIVE_ROOT}/LICENSE" in names
    assert f"{ARCHIVE_ROOT}/LICENSE.md" not in names
    assert f"{ARCHIVE_ROOT}/doc/about.html" in names
    assert f"{ARCHIVE_ROOT}/README.md" in names
    assert f"{ARCHIVE_ROOT}/plugin/core.py" in names
    assert f"{ARCHIVE_ROOT}/plugin/core_refactored.py" not in names
    assert not any("/plugin/models/" in name for name in names)
    assert all(name.startswith(f"{ARCHIVE_ROOT}/") for name in names)
    from scripts.build_plugin import language_catalog_aliases

    aliases = {alias for _src, alias in language_catalog_aliases(root, names)}
    assert f"{ARCHIVE_ROOT}/i18n/RUBEMHydrological_pt.qm" in aliases
    assert f"{ARCHIVE_ROOT}/i18n/RUBEMHydrological_en.qm" in aliases


@pytest.mark.unit
def test_installed_pydantic_satisfies_the_submodule_pin() -> None:
    """A usable Pydantic does not trigger another install."""
    from plugin.dependencies import ensure_pydantic

    ensure_pydantic()


@pytest.mark.unit
def test_missing_runtime_extras_prompt_install_when_pydantic_ok(monkeypatch) -> None:
    """Save/open can reach the install path when only humanize/dateutil are missing."""
    from plugin.dependencies import PydanticUnavailable, ensure_pydantic

    monkeypatch.setattr("plugin.dependencies._cached_pydantic_status", lambda: "ok")
    monkeypatch.setattr(
        "plugin.dependencies._activate_existing_environment", lambda: None
    )
    monkeypatch.setattr(
        "plugin.dependencies._pure_python_modules_missing",
        lambda: ["humanize", "dateutil"],
    )
    with pytest.raises(PydanticUnavailable, match="humanize"):
        ensure_pydantic()

    installs: list[bool] = []

    def fake_ensure() -> None:
        installs.append(True)

    monkeypatch.setattr("plugin.dependencies._ensure_isolated_extras", fake_ensure)
    ensure_pydantic(install=True)
    assert installs == [True]


@pytest.mark.unit
def test_submodule_path_is_the_pinned_checkout() -> None:
    """The runner looks at external/rubem-model and nowhere else."""
    path = submodule_path()
    assert path.name == "rubem-model"
    assert path.parent.name == "external"
    assert (path / "rubem" / "api.py").is_file()


@pytest.mark.unit
def test_missing_submodule_is_reported(tmp_path: Path) -> None:
    """A checkout without the package is not treated as an installed command."""
    with pytest.raises(FileNotFoundError, match="git submodule update --init"):
        ensure_submodule_on_path(tmp_path)


@pytest.mark.unit
def test_inactive_pcraster_tools_names_the_plugin_and_refuses_pip() -> None:
    """The message points at the QGIS plugin and does not offer pip."""
    with pytest.raises(RuntimeError, match="PCRaster Tools") as exc:
        assert_pcraster_tools([])
    text = str(exc.value)
    assert PCRASTER_TOOLS_ID in pcraster_tools_message()
    assert PCRASTER_TOOLS_URL in text
    assert "pip" in text
    assert "3.99" in text


@pytest.mark.unit
def test_resolve_host_python_prefers_prefix_over_sibling(tmp_path: Path) -> None:
    """The interpreter owning the stdlib prefix wins over a host sibling."""
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    (prefix / "python.exe").touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python.exe").touch()
    found = resolve_host_python(
        executable=bin_dir / "qgis-bin.exe",
        base_executable="",
        prefixes=[prefix],
        platform="win32",
        version_info=(3, 13),
    )
    assert found == prefix / "python.exe"


@pytest.mark.unit
def test_resolve_host_python_windows_osgeo_exact_version_first(
    tmp_path: Path,
) -> None:
    """OSGeo4W apps/Python<major><minor> beats other Python* directories."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for folder in ("Python312", "Python313"):
        app = tmp_path / "apps" / folder
        app.mkdir(parents=True)
        (app / "python.exe").touch()
    found = resolve_host_python(
        executable=bin_dir / "qgis-bin.exe",
        base_executable="",
        prefixes=[],
        platform="win32",
        version_info=(3, 13),
    )
    assert found == tmp_path / "apps" / "Python313" / "python.exe"


@pytest.mark.unit
def test_resolve_host_python_windows_skips_mismatched_python_apps(
    tmp_path: Path,
) -> None:
    """A Python310 apps folder must not be chosen for a 3.13 host."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for folder in ("Python310", "Python312"):
        app = tmp_path / "apps" / folder
        app.mkdir(parents=True)
        (app / "python.exe").touch()
    found = resolve_host_python(
        executable=bin_dir / "qgis-bin.exe",
        base_executable="",
        prefixes=[],
        platform="win32",
        version_info=(3, 13),
    )
    assert found is None


@pytest.mark.unit
def test_resolve_host_python_posix_sibling_and_none(tmp_path: Path) -> None:
    """A python3 sibling is used on POSIX; no candidate means None."""
    bin_dir = tmp_path / "MacOS"
    bin_dir.mkdir()
    (bin_dir / "python3").touch()
    found = resolve_host_python(
        executable=bin_dir / "QGIS",
        base_executable="",
        prefixes=[],
        platform="darwin",
        version_info=(3, 13),
    )
    assert found == bin_dir / "python3"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert (
        resolve_host_python(
            executable=empty / "qgis",
            base_executable="",
            prefixes=[],
            platform="linux",
            version_info=(3, 13),
        )
        is None
    )


@pytest.mark.unit
def test_configure_spawn_executable_raises_when_host_is_not_python(
    tmp_path: Path, monkeypatch
) -> None:
    """Spawn must not keep qgis-bin when no host Python can be resolved."""
    from plugin import engine as engine_mod

    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(engine_mod.sys, "executable", str(empty / "qgis-bin"))
    monkeypatch.setattr(
        engine_mod,
        "resolve_host_python",
        lambda **_kwargs: None,
    )
    with pytest.raises(RuntimeError, match="Python interpreter"):
        configure_spawn_executable()


@pytest.mark.unit
def test_ready_check_requires_native_pcraster_not_the_processing_plugin(
    monkeypatch,
) -> None:
    """QGIS 4 cannot install PCRaster Tools 0.4.0, so the gate is the import.

    The missing native dep is simulated so a correctly provisioned host still
    fails the assertion the same way CI does.
    """
    ensure_submodule_on_path()
    import rubem._deps as deps

    monkeypatch.setattr(deps, "missing_runtime_deps", lambda: ["pcraster"])
    monkeypatch.setattr(
        deps,
        "runtime_deps_message",
        lambda missing: f"missing {', '.join(missing)}",
    )
    with pytest.raises(ImportError, match="pcraster"):
        assert_ready()


@pytest.mark.unit
def test_run_project_forwards_to_isolated_model(monkeypatch, tmp_path: Path) -> None:
    """``run_project`` calls ``Model.from_file(...).run_isolated()`` after ready."""
    import sys
    import types

    config = tmp_path / "basin.json"
    config.write_text("{}", encoding="utf-8")
    out_dir = str(tmp_path / "out")

    class _Result:
        output_directory = out_dir

    class _Model:
        @classmethod
        def from_file(cls, path):
            assert path == str(config)
            return cls()

        def run_isolated(self):
            return _Result()

    monkeypatch.setattr("plugin.engine.assert_ready", lambda: tmp_path)
    monkeypatch.setattr("plugin.engine.configure_spawn_executable", lambda: None)
    rubem_pkg = types.ModuleType("rubem")
    rubem_api = types.ModuleType("rubem.api")
    rubem_api.Model = _Model
    monkeypatch.setitem(sys.modules, "rubem", rubem_pkg)
    monkeypatch.setitem(sys.modules, "rubem.api", rubem_api)

    from plugin.engine import run_project

    message = run_project(str(config))
    assert "RUBEM wrote" in message
    assert out_dir in message


def _isolated_dep_context(monkeypatch, env_dir: Path):
    """Isolate dependency imports to ``env_dir`` and restore host state cleanly."""
    import contextlib
    import importlib
    import sys

    prefixes = ("pydantic", "pydantic_core", "humanize", "dateutil")

    @contextlib.contextmanager
    def _ctx():
        monkeypatch.setenv("RUBEM_HYDROLOGICAL_PYTHON_DEPS", str(env_dir))
        saved_path = list(sys.path)
        saved_modules = {
            name: sys.modules.pop(name)
            for name in list(sys.modules)
            if any(
                name == prefix or name.startswith(f"{prefix}.") for prefix in prefixes
            )
        }
        sys.path[:] = [
            entry
            for entry in saved_path
            if "site-packages" not in entry and "dist-packages" not in entry
        ]
        importlib.invalidate_caches()
        try:
            yield
        finally:
            for name in list(sys.modules):
                if any(
                    name == prefix or name.startswith(f"{prefix}.")
                    for prefix in prefixes
                ):
                    sys.modules.pop(name, None)
            sys.modules.update(saved_modules)
            sys.path[:] = saved_path
            importlib.invalidate_caches()

    return _ctx()


def _write_fake_pydantic_dist(site_dir: Path, version: str = "2.12.0") -> None:
    dist_info = site_dir / f"pydantic-{version}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: pydantic\nVersion: {version}\n",
        encoding="utf-8",
    )


@pytest.mark.unit
def test_activate_existing_environment_adds_separate_platlib_and_purelib(
    tmp_path: Path, monkeypatch
) -> None:
    """Separate ``lib64`` (platlib) and ``lib`` (purelib) dirs are both activated."""
    import sys

    from plugin import dependencies as deps

    ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    env_dir = tmp_path / "python-deps"
    pure_site = env_dir / "lib" / ver / "site-packages"
    plat_site = env_dir / "lib64" / ver / "site-packages"
    pure_site.mkdir(parents=True)
    plat_site.mkdir(parents=True)

    _write_fake_pydantic_dist(pure_site, "2.12.0")
    (pure_site / "pydantic").mkdir()
    (pure_site / "pydantic" / "__init__.py").write_text(
        "import pydantic_core\n__version__ = '2.12.0'\n",
        encoding="utf-8",
    )
    (pure_site / "humanize").mkdir()
    (pure_site / "humanize" / "__init__.py").write_text("", encoding="utf-8")
    (pure_site / "dateutil").mkdir()
    (pure_site / "dateutil" / "__init__.py").write_text("", encoding="utf-8")
    (plat_site / "pydantic_core").mkdir()
    (plat_site / "pydantic_core" / "__init__.py").write_text(
        "__version__ = '2.33.0'\n", encoding="utf-8"
    )

    monkeypatch.setattr(deps.sys, "platform", "linux")
    monkeypatch.setattr(deps.sys, "platlibdir", "lib64", raising=False)
    with _isolated_dep_context(monkeypatch, env_dir):
        added = deps._activate_existing_environment()
        assert added == [plat_site, pure_site]
        assert sys.path.index(str(plat_site)) < sys.path.index(str(pure_site))
        deps.ensure_pydantic()
        import pydantic
        import pydantic_core

        assert pydantic.__version__ == "2.12.0"
        assert pydantic_core.__version__ == "2.33.0"


@pytest.mark.unit
def test_activate_existing_environment_deduplicates_lib64_symlink(
    tmp_path: Path, monkeypatch
) -> None:
    """When ``lib64 -> lib`` is a symlink, only one site-packages entry is added."""
    import os
    import sys

    from plugin import dependencies as deps

    ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    env_dir = tmp_path / "python-deps"
    pure_site = env_dir / "lib" / ver / "site-packages"
    pure_site.mkdir(parents=True)
    try:
        os.symlink("lib", env_dir / "lib64")
    except OSError:
        pytest.skip("symlinks unavailable in this environment")

    monkeypatch.setattr(deps.sys, "platform", "linux")
    monkeypatch.setattr(deps.sys, "platlibdir", "lib64", raising=False)
    with _isolated_dep_context(monkeypatch, env_dir):
        added = deps._activate_existing_environment()
        assert len(added) == 1
        assert added[0].resolve() == pure_site.resolve()


@pytest.mark.unit
def test_broken_pydantic_import_raises_pydantic_unavailable_and_repairs(
    tmp_path: Path, monkeypatch
) -> None:
    """A broken pydantic install triggers PydanticUnavailable and --force-reinstall."""
    import sys

    from plugin import dependencies as deps

    ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    env_dir = tmp_path / "python-deps"
    pure_site = env_dir / "lib" / ver / "site-packages"
    plat_site = env_dir / "lib64" / ver / "site-packages"
    pure_site.mkdir(parents=True)
    plat_site.mkdir(parents=True)
    (env_dir / "bin").mkdir(parents=True)
    (env_dir / "bin" / "python").touch()
    (env_dir / "pyvenv.cfg").write_text(
        f"version = {sys.version_info.major}.{sys.version_info.minor}.0\n",
        encoding="utf-8",
    )

    _write_fake_pydantic_dist(pure_site, "2.12.0")
    (pure_site / "pydantic").mkdir()
    (pure_site / "pydantic" / "_partial.py").write_text("X = 1\n", encoding="utf-8")
    (pure_site / "pydantic" / "__init__.py").write_text(
        "from . import _partial  # noqa: F401\n"
        "import pydantic_core\n"
        "__version__ = '2.12.0'\n",
        encoding="utf-8",
    )

    commands: list[list[str]] = []

    def fake_run(command: list[str]) -> None:
        commands.append(command)
        (plat_site / "pydantic_core").mkdir(exist_ok=True)
        (plat_site / "pydantic_core" / "__init__.py").write_text(
            "__version__ = '2.33.0'\n", encoding="utf-8"
        )
        (pure_site / "humanize").mkdir(exist_ok=True)
        (pure_site / "humanize" / "__init__.py").write_text("", encoding="utf-8")
        (pure_site / "dateutil").mkdir(exist_ok=True)
        (pure_site / "dateutil" / "__init__.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(deps.sys, "platform", "linux")
    monkeypatch.setattr(deps.sys, "platlibdir", "lib64", raising=False)
    monkeypatch.setattr(deps, "_run", fake_run)
    with _isolated_dep_context(monkeypatch, env_dir):
        with pytest.raises(deps.PydanticUnavailable, match="pydantic_core"):
            deps.ensure_pydantic(install=False)
        assert "pydantic" not in sys.modules
        assert "pydantic._partial" not in sys.modules

        deps.ensure_pydantic(install=True)
        import pydantic

        assert pydantic.__version__ == "2.12.0"

    assert len(commands) == 1
    assert "--force-reinstall" in commands[0]
    assert deps.PYDANTIC_REQUIREMENT in commands[0]


@pytest.mark.unit
def test_install_pydantic_recreates_venv_on_python_version_mismatch(
    tmp_path: Path, monkeypatch
) -> None:
    """An existing venv created by a different Python minor version is cleared."""
    from plugin import dependencies as deps

    env_dir = tmp_path / "python-deps"
    (env_dir / "bin").mkdir(parents=True)
    (env_dir / "bin" / "python").touch()
    (env_dir / "pyvenv.cfg").write_text("version = 3.99.0\n", encoding="utf-8")

    host_py = tmp_path / "host" / "python3.15"
    host_py.parent.mkdir(parents=True)
    host_py.touch()

    commands: list[list[str]] = []
    monkeypatch.setattr(deps.sys, "platform", "linux")
    monkeypatch.setattr(deps, "dependency_environment", lambda: env_dir)
    monkeypatch.setattr(deps, "resolve_host_python", lambda: host_py)
    monkeypatch.setattr(deps, "_run", commands.append)

    deps._install_pydantic()

    assert len(commands) == 2
    assert commands[0] == [str(host_py), "-m", "venv", "--clear", str(env_dir)]
    assert commands[1][1:4] == ["-m", "pip", "install"]


@pytest.mark.unit
def test_resolve_host_python_posix_prefers_exact_version_over_python3(
    tmp_path: Path,
) -> None:
    """On POSIX, ``python<major>.<minor>`` beats generic ``python3``."""
    prefix = tmp_path / "prefix"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "python3").touch()
    (bin_dir / "python3.15").touch()

    found = resolve_host_python(
        executable=tmp_path / "qgis",
        base_executable="",
        prefixes=[prefix],
        platform="linux",
        version_info=(3, 15),
    )
    assert found == bin_dir / "python3.15"
