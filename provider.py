"""Hermex terminal backend provider: classification, health checks, and environment creation."""

from __future__ import annotations

import functools
import json
import logging
import os
from typing import Any, Callable, Optional, TypeVar

from agent.terminal_env_provider import TerminalEnvironmentProvider

logger = logging.getLogger(__name__)

_INSTALL_URL = "https://docs.microsandbox.dev/getting-started/quickstart"
_DEFAULT_IMAGE = "nousresearch/hermes-sandbox:desktop"
_DEFAULT_IDLE_TIMEOUT = 1800

T = TypeVar("T")


def _resolve_config(
    key: str,
    default: T,
    *,
    env_var: Optional[str] = None,
    coerce: Callable[[Any], T] = lambda x: x,
) -> T:
    """3-step config resolution: config.yaml → env var → default.

    ``key`` is a dotted path under ``terminal`` (e.g. ``hermex_image``).
    ``coerce`` converts the raw string/value to the target type (e.g. ``int``).
    Errors at any step are swallowed so a misconfigured environment never
    prevents the provider from loading.
    """
    try:
        from hermes_cli.config import load_config_readonly
        raw = load_config_readonly().get("terminal", {}).get(key)
        if raw is not None and str(raw).strip():
            return coerce(raw)
    except Exception:
        pass

    if env_var:
        raw = os.environ.get(env_var, "").strip()
        if raw:
            return coerce(raw)

    return default


def _default_image() -> str:
    try:
        from hermes_cli.config_defaults import DEFAULT_SANDBOX_IMAGE
        return DEFAULT_SANDBOX_IMAGE
    except Exception:
        return _DEFAULT_IMAGE


def _parse_ports(raw: Any) -> Optional[dict]:
    """Parse hermex_ports config value into a {host_port: guest_port} dict.

    Accepts:
    - dict already (from YAML config): {"6080": 6080}  → {6080: 6080}
    - JSON string: '{"6080": 6080}'
    - "host:guest" string: "6080:6080"
    - "host:guest,host:guest" list string: "6080:6080,8080:8080"
    Returns None when raw is falsy or unparseable.
    """
    if not raw:
        return None
    if isinstance(raw, dict):
        try:
            return {int(k): int(v) for k, v in raw.items()}
        except (ValueError, TypeError):
            return None
    s = str(raw).strip()
    if not s:
        return None
    # Try JSON
    if s.startswith("{"):
        try:
            d = json.loads(s)
            return {int(k): int(v) for k, v in d.items()}
        except Exception:
            return None
    # Try "host:guest" or "host:guest,..."
    result: dict = {}
    for part in s.split(","):
        part = part.strip()
        if ":" in part:
            left, _, right = part.partition(":")
            try:
                result[int(left.strip())] = int(right.strip())
            except ValueError:
                return None
        else:
            return None
    return result or None


@functools.cache
def _microsandbox_importable() -> bool:
    """True when the microsandbox *SDK* package (not this plugin) is importable."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("microsandbox")
        if spec is None:
            return False
        # Reject if the resolved path points back to this plugin directory, which
        # would mean we found ourselves rather than the SDK.
        plugin_dir = os.path.dirname(os.path.abspath(__file__))
        origin = spec.origin or ""
        submod_paths = list(spec.submodule_search_locations or [])
        for loc in [origin] + submod_paths:
            if os.path.abspath(loc).startswith(plugin_dir):
                return False
        # Quick attribute check: the SDK exposes Sandbox at top-level.
        import microsandbox as _msb
        return hasattr(_msb, "Sandbox")
    except Exception:
        return False


class HermexProvider(TerminalEnvironmentProvider):
    """MicroSandbox microVM: an isolated lightweight VM on this machine (or cloud)."""

    is_remote = True
    is_container = True
    supports_streams = False
    cleanup_stops_processes = True

    @property
    def name(self) -> str:
        return "hermex"

    @property
    def display_name(self) -> str:
        return "Hermex (MicroSandbox)"

    @property
    def description(self) -> str:
        return "Lightweight microVM sandbox (MicroSandbox, local or cloud)."

    @property
    def env_description(self) -> str:
        return "a MicroSandbox microVM (Linux)"

    @property
    def strip_env_keys(self) -> frozenset:
        return frozenset({"MSB_API_KEY", "MSB_CONFIG_PATH", "MSB_HOME"})

    @property
    def default_cwd(self) -> Optional[str]:
        return "~"

    def is_available(self) -> bool:
        return _microsandbox_importable()

    def check_requirements(self, config: dict[str, Any]) -> bool:
        if not _microsandbox_importable():
            logger.error(
                "Hermex backend selected but the `microsandbox` package is not installed. "
                "Run: pip install microsandbox  (see %s)",
                _INSTALL_URL,
            )
            return False
        return True

    def probe(self) -> tuple[str, str]:
        if not _microsandbox_importable():
            return ("needs_setup", "microsandbox package not installed — run `pip install microsandbox`.")
        return ("ready", "")

    def setup_instructions(self) -> list[str]:
        image = _resolve_config("hermex_image", _default_image(), env_var="MSB_IMAGE")
        idle_timeout = _resolve_config("hermex_idle_timeout", _DEFAULT_IDLE_TIMEOUT, coerce=int)
        lines = []
        if not _microsandbox_importable():
            lines.append(f"Install the SDK: pip install microsandbox  ({_INSTALL_URL})")
        else:
            lines.append("microsandbox SDK: installed.")
        lines.append(
            f"Image: {image} "
            "(change with `hermes config set terminal.hermex_image <image>` or $MSB_IMAGE)."
        )
        lines.append(
            f"Idle timeout: {idle_timeout}s "
            "(change with `hermes config set terminal.hermex_idle_timeout <seconds>`)."
        )
        api_key = os.environ.get("MSB_API_KEY", "")
        if api_key:
            lines.append("MSB_API_KEY: set (remote cloud mode).")
        else:
            lines.append("MSB_API_KEY: not set — using local daemon mode.")
        config_path = _resolve_config("hermex_config_path", None, env_var="MSB_CONFIG_PATH") or None
        msb_home = _resolve_config("hermex_home", None, env_var="MSB_HOME") or None
        if config_path:
            lines.append(f"MSB config path: {config_path} (terminal.hermex_config_path / $MSB_CONFIG_PATH)")
        if msb_home:
            lines.append(f"MSB home: {msb_home} (terminal.hermex_home / $MSB_HOME)")
        raw_ports = _resolve_config("hermex_ports", None)
        ports = _parse_ports(raw_ports)
        if ports:
            lines.append(f"Ports: {ports} (terminal.hermex_ports).")
        return lines

    def doctor_checks(self) -> list[tuple[bool, str, str]]:
        sdk_ok = _microsandbox_importable()
        checks = [
            (sdk_ok, "microsandbox SDK",
             "(installed)" if sdk_ok else f"(not installed — pip install microsandbox; {_INSTALL_URL})"),
        ]
        if os.environ.get("MSB_API_KEY", ""):
            checks.append((True, "MSB credentials", "(MSB_API_KEY set — remote mode)"))
        else:
            checks.append((True, "MSB credentials", "(no MSB_API_KEY — local daemon mode)"))
        return checks

    def create_environment(
        self,
        *,
        cwd: str,
        timeout: int,
        task_id: str = "default",
        image: Optional[str] = None,
        container_config: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ):
        from .microsandbox_env import HermexEnvironment

        resolved_image = (image or "").strip() or _resolve_config(
            "hermex_image", _default_image(), env_var="MSB_IMAGE"
        )
        idle_timeout = _resolve_config("hermex_idle_timeout", _DEFAULT_IDLE_TIMEOUT, coerce=int)
        config_path = _resolve_config("hermex_config_path", None, env_var="MSB_CONFIG_PATH") or None
        msb_home = _resolve_config("hermex_home", None, env_var="MSB_HOME") or None
        raw_ports = _resolve_config("hermex_ports", None)
        ports = _parse_ports(raw_ports)
        cc = container_config or {}

        return HermexEnvironment(
            image=resolved_image,
            cwd=cwd,
            timeout=timeout,
            task_id=task_id,
            cpu=cc.get("container_cpu", 1),
            memory=cc.get("container_memory", 512),
            idle_timeout=idle_timeout,
            config_path=config_path,
            msb_home=msb_home,
            ports=ports,
        )
