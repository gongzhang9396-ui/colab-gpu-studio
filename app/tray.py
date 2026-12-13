from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw
import pystray

from .config import APP_ROOT

ICON_ICO_PATH = APP_ROOT / "app" / "static" / "app_icon.ico"
ICON_PNG_PATH = APP_ROOT / "app" / "static" / "app_icon.png"


def generate_app_icon(size: int = 256) -> Image.Image:
    """Draw a sharp modern GPU chip icon with cyan/emerald accent."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.08)
    radius = int(size * 0.22)
    # Dark obsidian rounded base
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=radius, fill=(13, 20, 36, 255), outline=(45, 212, 191, 255), width=max(4, size // 32))

    # Inner silicon die
    die_pad = int(size * 0.26)
    draw.rounded_rectangle(
        [die_pad, die_pad, size - die_pad, size - die_pad],
        radius=int(size * 0.1),
        fill=(19, 32, 56, 255),
        outline=(56, 189, 248, 255),
        width=max(3, size // 42),
    )

    # Glowing lightning/core diamond inside
    cx, cy = size // 2, size // 2
    r = int(size * 0.14)
    draw.polygon(
        [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)],
        fill=(16, 185, 129, 255),
    )
    r2 = int(size * 0.06)
    draw.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=(236, 253, 245, 255))

    # Chip pins around sides
    pin_w = max(4, size // 28)
    pin_len = int(size * 0.08)
    for frac in (0.34, 0.50, 0.66):
        pos = int(size * frac)
        # Top & bottom pins
        draw.rectangle([pos - pin_w // 2, die_pad - pin_len, pos + pin_w // 2, die_pad], fill=(56, 189, 248, 255))
        draw.rectangle([pos - pin_w // 2, size - die_pad, pos + pin_w // 2, size - die_pad + pin_len], fill=(56, 189, 248, 255))
        # Left & right pins
        draw.rectangle([die_pad - pin_len, pos - pin_w // 2, die_pad, pos + pin_w // 2], fill=(45, 212, 191, 255))
        draw.rectangle([size - die_pad, pos - pin_w // 2, size - die_pad + pin_len, pos + pin_w // 2], fill=(45, 212, 191, 255))

    return img


def ensure_icon_files() -> Path:
    ICON_ICO_PATH.parent.mkdir(parents=True, exist_ok=True)
    img = generate_app_icon(256)
    img.save(ICON_PNG_PATH, format="PNG")
    img.save(ICON_ICO_PATH, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ICON_ICO_PATH


class TrayController:
    """Windows system tray integration with live tooltip, emergency stop & notifications."""

    def __init__(
        self,
        on_show: Callable[[], None],
        on_refresh: Callable[[], None],
        on_stop_all: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self._on_show = on_show
        self._on_refresh = on_refresh
        self._on_stop_all = on_stop_all
        self._on_quit = on_quit
        self._icon: Optional[pystray.Icon] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        ensure_icon_files()
        image = generate_app_icon(64)
        menu = pystray.Menu(
            pystray.MenuItem("打开 Colab GPU Studio", lambda icon, item: self._on_show(), default=True),
            pystray.MenuItem("刷新余额与会话", lambda icon, item: self._on_refresh()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🛑 紧急释放全部 GPU", lambda icon, item: self._on_stop_all()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("彻底退出程序", lambda icon, item: self._on_quit()),
        )
        self._icon = pystray.Icon("colab_gpu_studio", image, "Colab GPU Studio", menu)
        self._thread = threading.Thread(target=self._icon.run, daemon=True, name="tray-thread")
        self._thread.start()

    def update_tooltip(self, text: str) -> None:
        if self._icon:
            try:
                self._icon.title = text[:120]
            except Exception:
                pass

    def notify(self, title: str, message: str) -> None:
        if self._icon:
            try:
                self._icon.notify(message[:240], title[:64])
            except Exception:
                pass

    def stop(self) -> None:
        if self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
