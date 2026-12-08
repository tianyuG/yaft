"""PhotoPainter push buttons → app commands ("next", "previous").

Commands go through a queue so a future ESP32 / USB / network remote can feed
the same queue.
"""

from __future__ import annotations

import logging
import queue

from .config import ButtonsConfig

log = logging.getLogger(__name__)


def attach_buttons(cfg: ButtonsConfig, commands: queue.Queue) -> list:
    pins = {"next": cfg.next_gpio, "previous": cfg.previous_gpio}
    if all(p < 0 for p in pins.values()):
        return []
    try:
        from gpiozero import Button  # type: ignore
    except ImportError:
        log.warning("gpiozero not installed; buttons disabled")
        return []
    buttons = []
    for cmd, pin in pins.items():
        if pin < 0:
            continue
        b = Button(pin, pull_up=True, bounce_time=0.05)
        b.when_pressed = lambda c=cmd: commands.put(c)
        buttons.append(b)
        log.info("button on GPIO%d → %s", pin, cmd)
    return buttons
