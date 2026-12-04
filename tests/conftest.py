"""Root conftest: install Hermes stubs before any hermex module is imported.

Uses pytest_configure (called before collection) so stubs are in sys.modules
before pytest attempts to import the hermex package.

Stubs needed:
- agent.* — for provider.py's TerminalEnvironmentProvider base class
- tools.environments.base — for HermexEnvironment's BaseEnvironment inheritance
- hermes_cli.* — for provider.py's config resolution

tools.environments.path_utils and terminal_backends.* are no longer stubbed
here: those symbols are accessed only at runtime via HermesRuntime, and tests
inject FakeHermesRuntime to satisfy that seam instead.
"""

from __future__ import annotations

import sys
import types
from typing import Any, Callable


def _stub(name: str, **attrs) -> types.ModuleType:
    if name in sys.modules:
        return sys.modules[name]
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


# ---------------------------------------------------------------------------
# FakeHermesRuntime — satisfies the HermesRuntime protocol for tests
# ---------------------------------------------------------------------------

class _FakeProcessHandle:
    def __init__(self, exec_fn: Callable, cancel_fn: Callable):
        self._exec_fn = exec_fn

    def run(self):
        return self._exec_fn()


class FakeHermesRuntime:
    """Test double for HermesRuntime — no real Hermes runtime imports needed."""

    def process_handle_factory(self, exec_fn: Callable, cancel_fn: Callable) -> Any:
        return _FakeProcessHandle(exec_fn, cancel_fn)

    def sanitize_task_id(self, task_id: str) -> str:
        return task_id


# ---------------------------------------------------------------------------
# Hermes module stubs (installed before collection)
# ---------------------------------------------------------------------------

class _BaseEnv:
    def __init__(self, *, cwd="~", timeout=60):
        self.cwd = cwd
        self.timeout = timeout

    def init_session(self):
        pass


class _TerminalEnvProvider:
    pass


def pytest_configure(config):
    """Install Hermes stubs before pytest imports any hermex module."""
    _stub("agent", TerminalEnvironmentProvider=_TerminalEnvProvider)
    _stub("agent.terminal_env_provider", TerminalEnvironmentProvider=_TerminalEnvProvider)
    _stub("tools")
    _stub("tools.environments")
    _stub("tools.environments.base", BaseEnvironment=_BaseEnv)
    _stub("hermes_cli")
    _stub("hermes_cli.config", load_config_readonly=lambda: {})
    _stub("hermes_cli.config_defaults", DEFAULT_SANDBOX_IMAGE="nousresearch/hermes-sandbox:desktop")

