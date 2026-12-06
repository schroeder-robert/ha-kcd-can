"""Make the protocol/client modules importable without Home Assistant.

The integration package ``__init__`` imports Home Assistant. For the pure
protocol tests we register the package as a bare module so that importing
``custom_components.kcd_can.protocol`` does not execute that ``__init__``.
"""

from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT / "custom_components" / "kcd_can"

try:  # Full HA test environment available: use the real package.
    import homeassistant  # noqa: F401
except ImportError:
    for name, path in (
        ("custom_components", ROOT / "custom_components"),
        ("custom_components.kcd_can", PACKAGE_DIR),
    ):
        module = types.ModuleType(name)
        module.__path__ = [str(path)]
        sys.modules.setdefault(name, module)


try:  # Use pytest-asyncio when installed (CI), otherwise a minimal runner.
    import pytest_asyncio  # noqa: F401
except ImportError:
    import asyncio
    import inspect

    import pytest

    @pytest.hookimpl(tryfirst=True)
    def pytest_pyfunc_call(pyfuncitem):
        if inspect.iscoroutinefunction(pyfuncitem.obj):
            args = {
                name: pyfuncitem.funcargs[name]
                for name in pyfuncitem._fixtureinfo.argnames
            }
            asyncio.run(pyfuncitem.obj(**args))
            return True
        return None
