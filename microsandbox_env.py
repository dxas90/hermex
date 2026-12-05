"""Hermex MicroSandbox microVM execution environment.

One sandbox per Hermes environment instance: created on __init__, stopped on
cleanup() (preserving disk state for reconnect). Sandbox name is
``hermes-{task_id}`` so the same task always reuses the same VM via
connect_or_create semantics.

The MSB Python SDK is fully async; we bridge it to Hermes' synchronous
BaseEnvironment contract via _ThreadedProcessHandle — the same adapter pattern
used by Modal and Daytona backends in Hermes core.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Callable, Optional
from typing import Protocol, runtime_checkable

from .async_bridge import run_sync

logger = logging.getLogger(__name__)

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[mGKHF]")


# ---------------------------------------------------------------------------
# HermesRuntime protocol — the narrow seam between hermex and Hermes core
# ---------------------------------------------------------------------------

class HermesRuntime(Protocol):
    """Everything hermex needs from Hermes at runtime, behind one seam.

    Covers the two symbols used as *values* at runtime:
    - _ThreadedProcessHandle (wraps exec/cancel into a process handle)
    - sanitize_task_id_for_path (slugifies a Hermes task id)

    BaseEnvironment is NOT part of this protocol — HermexEnvironment inherits
    from it directly at class-definition time, via the tools.environments.base
    stub in conftest.  The runtime seam covers only the runtime call sites.
    """

    def process_handle_factory(self, exec_fn: Callable, cancel_fn: Callable) -> Any:
        """Return a _ThreadedProcessHandle for the given exec/cancel pair."""
        ...

    def sanitize_task_id(self, task_id: str) -> str:
        """Return a filesystem-safe slug for a Hermes task id."""
        ...


class _RealHermesRuntime:
    """Default HermesRuntime: delegates to the real Hermes modules."""

    def process_handle_factory(self, exec_fn: Callable, cancel_fn: Callable) -> Any:
        from terminal_backends.environment_output import _ThreadedProcessHandle
        return _ThreadedProcessHandle(exec_fn, cancel_fn)

    def sanitize_task_id(self, task_id: str) -> str:
        from tools.environments.path_utils import sanitize_task_id_for_path
        return sanitize_task_id_for_path(task_id)


def _sandbox_name(task_id: str, hermes: HermesRuntime) -> str:
    """Stable, MSB-safe sandbox name from a Hermes task id.

    MSB names must be DNS-label-safe (lowercase alphanumeric + hyphens, ≤63 chars).
    """
    slug = hermes.sanitize_task_id(task_id).lower()
    slug = re.sub(r"[^a-z0-9-]", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    slug = slug[:48] or uuid.uuid4().hex[:12]
    return f"hermes-{slug}"


# ---------------------------------------------------------------------------
# Sandbox handle protocol — the seam between HermexEnvironment and the SDK
# ---------------------------------------------------------------------------

@runtime_checkable
class SandboxHandle(Protocol):
    """Minimal interface HermexEnvironment needs from a sandbox.

    Both the real microsandbox.Sandbox and test fakes satisfy this protocol.
    HermexEnvironment never imports microsandbox directly; it only calls these
    three methods through the handle returned by its sandbox_factory.
    """

    async def ensure_running(self) -> None: ...
    async def exec(self, program: str, args: list[str], *, timeout: float) -> Any: ...
    async def stop(self) -> None: ...


# Type alias for the factory callable
SandboxFactory = Callable[
    [str, str, int, int, int, Optional[str], Optional[str], Optional[dict]],
    # name, image, cpus, memory, idle_timeout, config_path, msb_home, ports
    Any,  # coroutine returning SandboxHandle
]


async def _real_sandbox_factory(
    name: str,
    image: str,
    cpus: int,
    memory: int,
    idle_timeout: int,
    config_path: Optional[str] = None,
    msb_home: Optional[str] = None,
    ports: Optional[dict] = None,
) -> SandboxHandle:
    """Default factory: connect or create a real MicroSandbox VM.

    config_path and msb_home are forwarded through LocalContext so they take
    effect even when MSB_CONFIG_PATH / MSB_HOME were set after the gateway
    launched (the Rust layer only reads those env vars at process start).
    Priority: explicit arg > env var.
    """
    import os
    from microsandbox import Sandbox

    resolved_config = config_path or os.environ.get("MSB_CONFIG_PATH")
    resolved_home = msb_home or os.environ.get("MSB_HOME")

    extra_kwargs: dict = {}
    if ports:
        extra_kwargs["ports"] = ports

    if resolved_config or resolved_home:
        from microsandbox_core.contexts import LocalContext
        ctx_kwargs: dict = {}
        if resolved_config:
            ctx_kwargs["config_path"] = resolved_config
        if resolved_home:
            ctx_kwargs["home"] = resolved_home
        sandboxes = Sandbox.ctx(LocalContext(**ctx_kwargs))
        sb = await sandboxes.connect_or_create(
            name,
            image=image,
            cpus=cpus,
            memory=memory,
            idle_timeout=idle_timeout,
            ephemeral=False,
            **extra_kwargs,
        )
    else:
        sb = await Sandbox.connect_or_create(
            name,
            image=image,
            cpus=cpus,
            memory=memory,
            idle_timeout=idle_timeout,
            ephemeral=False,
            **extra_kwargs,
        )
    # Detach so the sandbox is NOT auto-destroyed when this handle goes out
    # of scope; _stop_sandbox() / destroy are the only exit paths.
    await sb.detach()
    return sb


from tools.environments.base import BaseEnvironment


_DEFAULT_HERMES = _RealHermesRuntime()


class HermexEnvironment(BaseEnvironment):
    """Hermes execution environment backed by a MicroSandbox microVM.

    Lifecycle: __init__ creates or reconnects to the named sandbox;
    _run_bash() runs each command inside it; cleanup() stops it (preserving
    state for the next session).

    Two constructor seams for testing:
    - ``sandbox_factory``: inject a coroutine factory returning a fake
      SandboxHandle to exercise the full lifecycle without a live daemon.
    - ``hermes_runtime``: inject a FakeHermesRuntime to avoid importing
      optional Hermes modules (_ThreadedProcessHandle, sanitize_task_id_for_path)
      at module level, reducing the stub footprint in conftest.
    """

    _passwordless_sudo_probe_supported = False

    def __init__(
        self,
        image: str,
        cwd: str = "~",
        timeout: int = 60,
        task_id: str = "default",
        cpu: int = 1,
        memory: int = 512,
        idle_timeout: int = 1800,
        config_path: Optional[str] = None,
        msb_home: Optional[str] = None,
        ports: Optional[dict] = None,
        sandbox_factory: Optional[SandboxFactory] = None,
        hermes_runtime: Optional[HermesRuntime] = None,
    ) -> None:
        self._hermes: HermesRuntime = hermes_runtime or _DEFAULT_HERMES
        super().__init__(cwd=cwd, timeout=timeout)
        self._image = image
        self._cpu = cpu
        self._memory = memory
        self._idle_timeout = idle_timeout
        self._config_path = config_path
        self._msb_home = msb_home
        self._ports = ports
        self._sandbox_name = _sandbox_name(task_id, self._hermes)
        self._sandbox_factory = sandbox_factory or _real_sandbox_factory
        self._sb: Optional[SandboxHandle] = None
        self._stopping = False

        self._start_sandbox()
        self._ensure_system_dbus()
        self.init_session()

    # ------------------------------------------------------------------
    # Sandbox lifecycle
    # ------------------------------------------------------------------

    def _start_sandbox(self) -> None:
        logger.info(
            "Hermex: starting sandbox %r (image=%s cpu=%s memory=%sMiB idle_timeout=%ss)",
            self._sandbox_name, self._image, self._cpu, self._memory, self._idle_timeout,
        )
        try:
            self._sb = run_sync(self._sandbox_factory(
                self._sandbox_name,
                self._image,
                int(self._cpu),
                int(self._memory),
                int(self._idle_timeout),
                self._config_path,
                self._msb_home,
                self._ports,
            ))
            logger.info("Hermex: sandbox %r ready.", self._sandbox_name)
        except Exception as exc:
            raise RuntimeError(
                f"Failed to start Hermex sandbox {self._sandbox_name!r}: {exc}"
            ) from exc

    def _ensure_system_dbus(self) -> None:
        """Start the dbus system daemon if it isn't already running.

        xfdesktop unconditionally tries to connect to the system bus during init and exits
        when it can't (the socket at /run/dbus/system_bus_socket is absent in a fresh microVM
        because dbus-daemon --system was never started).  Running it here — once per sandbox
        resume, as root — means the socket exists before ``sandbox_host.start()`` launches
        the desktop.  Idempotent: the check exits 0 if the socket already exists.
        """
        sb = self._sb
        if sb is None:
            return
        try:
            script = (
                "if [ -S /run/dbus/system_bus_socket ]; then exit 0; fi; "
                "mkdir -p /run/dbus; "
                "dbus-daemon --system --fork 2>/dev/null || true; "
                "for _ in $(seq 1 20); do [ -S /run/dbus/system_bus_socket ] && exit 0; sleep 0.1; done"
            )
            result = run_sync(sb.exec("bash", ["-c", script], timeout=10.0))
            if result.exit_code != 0:
                logger.debug("Hermex: system dbus setup exited %d (non-fatal)", result.exit_code)
            else:
                logger.debug("Hermex: system dbus ready.")
        except Exception as exc:
            logger.debug("Hermex: system dbus setup failed (non-fatal): %s", exc)

    def _stop_sandbox(self) -> None:
        """Stop the sandbox, preserving its disk state for the next session."""
        if self._sb is None:
            return
        sb = self._sb
        try:
            async def _do_stop() -> None:
                try:
                    await sb.stop()
                except Exception:
                    pass  # VM may already be stopped or gone
            run_sync(_do_stop())
            logger.info("Hermex: sandbox %r stopped.", self._sandbox_name)
        except Exception as exc:
            logger.warning(
                "Hermex: failed to stop sandbox %r: %s",
                self._sandbox_name, exc,
            )
        finally:
            self._sb = None

    def cleanup(self) -> None:
        """Stop the sandbox. Called by Hermes on session teardown or idle reap.

        Stops (not destroys) so disk state survives for the next session.
        Background processes inside the VM are terminated when the VM stops.
        """
        self._stopping = True
        self._stop_sandbox()

    # ------------------------------------------------------------------
    # Command execution
    # ------------------------------------------------------------------

    def _run_bash(
        self,
        cmd_string: str,
        *,
        login: bool = False,
        timeout: int = 120,
        stdin_data: str | None = None,
    ) -> Any:
        """Execute a shell command inside the sandbox.

        Returns a _ThreadedProcessHandle so BaseEnvironment's poll-based
        _wait_for_process loop can drain output and check for interrupts —
        identical to how Modal and Daytona backends work in Hermes core.
        """
        sb = self._sb

        def exec_fn() -> tuple[str, int]:
            if self._stopping or sb is None:
                return ("[Hermex: sandbox not running]", 1)
            try:
                result = run_sync(self._async_run(cmd_string, sb=sb, timeout=timeout))
                output = _ANSI_ESCAPE.sub("", result["output"])
                return (output, result["exit_code"])
            except Exception as exc:
                return (f"[Hermex error: {exc}]", 1)

        def cancel_fn() -> None:
            # No per-command cancellation API in MSB SDK; the idle_timeout
            # on the VM and Hermes' own interrupt machinery handle this.
            pass

        return self._hermes.process_handle_factory(exec_fn, cancel_fn)

    async def _async_run(self, cmd_string: str, *, sb: SandboxHandle, timeout: int) -> dict:
        await sb.ensure_running()

        # BaseEnvironment's CWD-tracking wrapper script uses bash built-ins
        # (builtin cd, builtin printf, builtin shopt, etc.) so we must invoke
        # bash, not sh (which on Linux is typically dash and lacks those builtins).
        result = await sb.exec("bash", ["-c", cmd_string], timeout=float(timeout))

        stdout = result.stdout_text or ""
        stderr = result.stderr_text or ""
        combined = stdout + (("\n" + stderr) if stderr.strip() else "")
        return {"output": combined.rstrip("\n"), "exit_code": result.exit_code}

    def get_temp_dir(self) -> str:
        return "/tmp"

    def exec_prefix(self, *, user: Optional[str] = None, interactive: bool = True) -> Optional[list[str]]:
        """Return the local argv prefix that runs its remainder inside the MicroSandbox VM.

        Used by Hermes' ``terminal_backends.streams`` module to relay the RFB byte stream
        for the bot desktop feature (``bot_desktop.placement: terminal``).

        When ``user`` is given, wraps with ``runuser -u <user> --`` so the remainder runs
        as that user inside the sandbox.  Hermes passes ``user="pn"`` for all bot desktop
        operations (Xvnc, xfwm4, etc.); without this Chromium and xfdesktop refuse to run
        as root and the display stays black.

        ``runuser`` (util-linux) is preferred over ``sudo``: it works unconditionally when
        the caller is root (no sudoers entry required, no PAM overhead).  The
        ``nousresearch/hermes-sandbox:desktop`` image ships it at ``/usr/sbin/runuser``.

        ``interactive`` is ignored — ``msb sandbox exec`` keeps stdin open by default.
        """
        prefix = ["msb", "sandbox", "exec", self._sandbox_name, "--"]
        env_overrides: list[str] = []
        if self._msb_home:
            env_overrides.append(f"MSB_HOME={self._msb_home}")
        if self._config_path:
            env_overrides.append(f"MSB_CONFIG_PATH={self._config_path}")
        if env_overrides:
            prefix = ["env"] + env_overrides + prefix
        if user:
            prefix = prefix + ["runuser", "-u", user, "--"]
        return prefix
