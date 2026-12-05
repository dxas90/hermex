"""Tests for HermexEnvironment using the sandbox factory seam.

No live MicroSandbox daemon required: FakeSandbox satisfies the SandboxHandle
protocol and records every call so assertions can verify lifecycle behaviour.

Stubs for Hermes internals are installed by conftest.py before collection.
"""

from __future__ import annotations

from typing import Any

import pytest

from hermex.microsandbox_env import (
    HermexEnvironment,
    SandboxHandle,
    _sandbox_name,
)
from tests.conftest import FakeHermesRuntime


# ---------------------------------------------------------------------------
# Fake sandbox
# ---------------------------------------------------------------------------

class FakeExecResult:
    def __init__(self, stdout: str = "", stderr: str = "", exit_code: int = 0):
        self.stdout_text = stdout
        self.stderr_text = stderr
        self.exit_code = exit_code


class FakeSandbox:
    """Test double for a MicroSandbox VM. Satisfies SandboxHandle."""

    def __init__(self, exec_output: str = "hello", exec_exit_code: int = 0):
        self._exec_output = exec_output
        self._exec_exit_code = exec_exit_code
        self.ensure_running_calls: int = 0
        self.exec_calls: list[tuple[str, list[str]]] = []
        self.stop_calls: int = 0
        self.stop_raises: Exception | None = None

    async def ensure_running(self) -> None:
        self.ensure_running_calls += 1

    async def exec(self, program: str, args: list[str], *, timeout: float) -> FakeExecResult:
        self.exec_calls.append((program, args))
        return FakeExecResult(
            stdout=self._exec_output,
            exit_code=self._exec_exit_code,
        )

    async def stop(self) -> None:
        self.stop_calls += 1
        if self.stop_raises:
            raise self.stop_raises


def make_factory(fake: FakeSandbox):
    """Return a sandbox_factory coroutine that always yields ``fake``."""
    async def factory(name, image, cpus, memory, idle_timeout, config_path=None, msb_home=None, ports=None):
        return fake
    return factory


def make_env(fake: FakeSandbox, **kwargs) -> HermexEnvironment:
    defaults = dict(image="test/image:latest", task_id="test-task")
    defaults.update(kwargs)
    return HermexEnvironment(
        **defaults,
        sandbox_factory=make_factory(fake),
        hermes_runtime=FakeHermesRuntime(),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestSandboxFactorySeam:

    def test_fake_satisfies_protocol(self):
        assert isinstance(FakeSandbox(), SandboxHandle)

    def test_start_calls_factory(self):
        fake = FakeSandbox()
        env = make_env(fake)
        assert env._sb is fake

    def test_exec_reaches_fake_sandbox(self):
        fake = FakeSandbox(exec_output="world", exec_exit_code=0)
        env = make_env(fake)

        handle = env._run_bash("echo world")
        output, code = handle.run()

        assert output == "world"
        assert code == 0
        assert fake.ensure_running_calls == 1
        # The first exec call is _ensure_system_dbus; the second is our command.
        assert fake.exec_calls[-1] == ("bash", ["-c", "echo world"])

    def test_cleanup_stops_sandbox(self):
        fake = FakeSandbox()
        env = make_env(fake)

        env.cleanup()

        assert fake.stop_calls == 1
        assert env._sb is None
        assert env._stopping is True

    def test_cleanup_tolerates_stop_error(self):
        fake = FakeSandbox()
        fake.stop_raises = RuntimeError("already gone")
        env = make_env(fake)

        env.cleanup()  # must not raise

        assert env._sb is None

    def test_exec_after_cleanup_returns_error(self):
        fake = FakeSandbox()
        env = make_env(fake)
        exec_calls_before_cleanup = len(fake.exec_calls)
        env.cleanup()

        handle = env._run_bash("ls")
        output, code = handle.run()

        assert "not running" in output
        assert code == 1
        # No new exec calls after cleanup (the dbus setup ran before cleanup)
        assert len(fake.exec_calls) == exec_calls_before_cleanup

    def test_stderr_appended_to_stdout(self):
        fake = FakeSandbox()

        async def exec_with_stderr(program, args, *, timeout):
            return FakeExecResult(stdout="out", stderr="err")

        fake.exec = exec_with_stderr
        env = make_env(fake)

        handle = env._run_bash("cmd")
        output, _ = handle.run()

        assert "out" in output
        assert "err" in output


class TestExecPrefix:

    def test_no_user_returns_basic_prefix(self):
        fake = FakeSandbox()
        env = make_env(fake, task_id="abc")
        prefix = env.exec_prefix()
        assert prefix == ["msb", "sandbox", "exec", "hermes-abc", "--"]

    def test_user_adds_runuser_wrapper(self):
        fake = FakeSandbox()
        env = make_env(fake, task_id="abc")
        prefix = env.exec_prefix(user="pn")
        assert prefix == ["msb", "sandbox", "exec", "hermes-abc", "--", "runuser", "-u", "pn", "--"]

    def test_msb_home_prepends_env(self):
        fake = FakeSandbox()
        env = make_env(fake, task_id="abc", msb_home="/data/.msb")
        prefix = env.exec_prefix()
        assert prefix == ["env", "MSB_HOME=/data/.msb", "msb", "sandbox", "exec", "hermes-abc", "--"]

    def test_msb_home_with_user(self):
        fake = FakeSandbox()
        env = make_env(fake, task_id="abc", msb_home="/data/.msb")
        prefix = env.exec_prefix(user="pn")
        assert prefix == [
            "env", "MSB_HOME=/data/.msb",
            "msb", "sandbox", "exec", "hermes-abc", "--",
            "runuser", "-u", "pn", "--",
        ]

    def test_config_path_prepends_env(self):
        fake = FakeSandbox()
        env = make_env(fake, task_id="abc", config_path="/etc/msb.json")
        prefix = env.exec_prefix()
        assert prefix == ["env", "MSB_CONFIG_PATH=/etc/msb.json", "msb", "sandbox", "exec", "hermes-abc", "--"]

    def test_interactive_ignored(self):
        fake = FakeSandbox()
        env = make_env(fake, task_id="abc")
        assert env.exec_prefix(interactive=True) == env.exec_prefix(interactive=False)


class TestSandboxName:

    def test_prefixed_with_hermes(self):
        assert _sandbox_name("my-task", FakeHermesRuntime()).startswith("hermes-")

    def test_dns_safe(self):
        import re
        name = _sandbox_name("Task With Spaces & Symbols!", FakeHermesRuntime())
        assert name == name.lower()
        assert re.fullmatch(r"[a-z0-9-]+", name)

    def test_max_length(self):
        assert len(_sandbox_name("a" * 100, FakeHermesRuntime())) <= 63

    def test_empty_task_id_gets_random_suffix(self):
        name = _sandbox_name("", FakeHermesRuntime())
        assert name.startswith("hermes-")
        assert len(name) > len("hermes-")
