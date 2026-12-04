"""hermex — MicroSandbox microVM terminal backend for Hermes Agent.

Select with ``terminal.backend: hermex``; the image comes from
``terminal.hermex_image`` (or ``MSB_IMAGE``) and defaults to the Hermes
sandbox image. See README.md.
"""

from __future__ import annotations


def register(ctx) -> None:
    from .provider import HermexProvider
    ctx.register_terminal_environment_provider(HermexProvider())
