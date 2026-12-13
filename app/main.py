from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from .api import StudioCore, create_control_app
from .tray import TrayController, ensure_icon_files


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def wait_for_server(host: str, port: int, timeout: float = 15.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if is_port_open(host, port):
            return True
        time.sleep(0.15)
    return False


def hide_console_window() -> None:
    """Hide any attached Windows console window without affecting GUI windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE console only
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Colab GPU Studio Desktop App")
    parser.add_argument("--web", action="store_true", help="Open in default web browser instead of desktop window")
    parser.add_argument("--headless", action="store_true", help="Run backend & gateway without GUI window or tray")
    parser.add_argument("--port", type=int, default=0, help="Override control plane UI port")
    args = parser.parse_args()

    if not args.headless and not args.web:
        hide_console_window()

    ensure_icon_files()

    tray_ref: list[TrayController] = []

    def desktop_notify(title: str, body: str) -> None:
        if tray_ref:
            tray_ref[0].notify(title, body)

    core = StudioCore(on_desktop_notify=desktop_notify)
    cfg = core.store.get_config()
    ui_port = args.port or int(cfg.get("ui_port", 18765))
    ui_host = "127.0.0.1"
    ui_url = f"http://{ui_host}:{ui_port}"

    # Single-instance check: if already running, bring existing desktop window to front (fallback to browser)
    if is_port_open(ui_host, ui_port):
        print(f"Colab GPU Studio is already running at {ui_url}")
        if not args.headless:
            brought = False
            try:
                import urllib.request
                req = urllib.request.Request(f"{ui_url}/api/window/show", method="POST")
                with urllib.request.urlopen(req, timeout=2) as r:
                    brought = (r.status == 200)
            except Exception:
                brought = False
            if not brought:
                webbrowser.open(ui_url)
        return

    core.start_background_services()
    control_app = create_control_app(core)

    server_cfg = uvicorn.Config(control_app, host=ui_host, port=ui_port, log_level="warning", access_log=False)
    server = uvicorn.Server(server_cfg)
    server_thread = threading.Thread(target=server.run, daemon=True, name="control-server")
    server_thread.start()

    if not wait_for_server(ui_host, ui_port, timeout=15.0):
        print("Failed to start Colab GPU Studio control server!", file=sys.stderr)
        sys.exit(1)

    # Background initial sync across ALL authenticated accounts (non-blocking so window appears immediately!)
    def initial_sync() -> None:
        try:
            fleet = core.sessions.refresh_all_accounts()
            if tray_ref:
                tray_ref[0].update_tooltip(
                    f"Colab GPU Studio | 全账号活跃 {fleet['total_sessions']} 台 | {fleet['total_usage_rate']} CU/hr | 总余额 {fleet['total_balance']} CU"
                )
        except Exception:
            pass

    threading.Thread(target=initial_sync, daemon=True, name="initial-sync").start()

    # Periodic tray tooltip updater
    stop_tooltip_ev = threading.Event()

    def tooltip_loop() -> None:
        while not stop_tooltip_ev.is_set():
            try:
                fleet = core.sessions.build_fleet_summary()
                g = core.gacha.status()
                prefix = "🎯抽卡中 | " if g.get("running") else ""
                if tray_ref:
                    tray_ref[0].update_tooltip(
                        f"{prefix}Colab Studio ({fleet['ready_accounts_count']}号) | 活跃 {fleet['total_sessions']} 台 | {fleet['total_usage_rate']} CU/hr"
                    )
            except Exception:
                pass
            stop_tooltip_ev.wait(15)

    threading.Thread(target=tooltip_loop, daemon=True, name="tooltip-loop").start()

    if args.headless:
        print(f"Colab GPU Studio running headless at {ui_url} (Gateway: {core.gateway.status()['local_base_url']})")
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            stop_tooltip_ev.set()
            core.shutdown()
            server.should_exit = True
        return

    if args.web:
        webbrowser.open(ui_url)
        print(f"Colab GPU Studio Web UI opened at {ui_url}. Press Ctrl+C to stop.")
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            stop_tooltip_ev.set()
            core.shutdown()
            server.should_exit = True
        return

    # Desktop window (pywebview Edge WebView2) + Windows System Tray
    import webview

    quitting = {"flag": False, "first_hide_notified": False}
    window = webview.create_window(
        title="Colab GPU Studio — 抽卡 · 托管 · 保活 · 本地网关",
        url=ui_url,
        width=1360,
        height=860,
        min_size=(1040, 680),
        background_color="#090d16",
        text_select=True,
    )

    def show_window() -> None:
        try:
            window.show()
            window.restore()
            window.on_top = True
            time.sleep(0.12)
            window.on_top = False
        except Exception:
            pass

    @control_app.post("/api/window/show")
    async def api_show_window():
        threading.Thread(target=show_window, daemon=True).start()
        return {"ok": True}

    def refresh_from_tray() -> None:
        threading.Thread(target=initial_sync, daemon=True).start()

    def stop_all_from_tray() -> None:
        def _do() -> None:
            core.gacha.stop()
            core.sessions.stop_all_sessions(all_accounts=True)
            desktop_notify("Colab GPU Studio", "已执行全部释放，当前扣费速率已核对归零。")

        threading.Thread(target=_do, daemon=True).start()

    def quit_app() -> None:
        quitting["flag"] = True
        stop_tooltip_ev.set()
        if tray_ref:
            tray_ref[0].stop()
        core.shutdown()
        server.should_exit = True
        try:
            window.destroy()
        except Exception:
            os._exit(0)

    tray = TrayController(
        on_show=show_window,
        on_refresh=refresh_from_tray,
        on_stop_all=stop_all_from_tray,
        on_quit=quit_app,
    )
    tray_ref.append(tray)
    tray.start()

    def on_closing() -> bool:
        if quitting["flag"]:
            return True
        if core.store.get_config().get("minimize_to_tray", True):
            try:
                window.hide()
            except Exception:
                pass
            if not quitting["first_hide_notified"]:
                quitting["first_hide_notified"] = True
                tray.notify("已最小化到系统托盘", "抽卡巡检、自动保活与本地 API 网关仍在后台运行。右键托盘图标可彻底退出。")
            return False
        quitting["flag"] = True
        stop_tooltip_ev.set()
        tray.stop()
        core.shutdown()
        server.should_exit = True
        return True

    window.events.closing += on_closing

    try:
        webview.start(gui="edgechromium", debug=False)
    except Exception as exc:
        import traceback
        from .config import LOGS_DIR
        (LOGS_DIR / "gui_crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        core.bus.emit("system", f"桌面窗口启动异常: {exc}", level="error")
        webbrowser.open(ui_url)
        while server_thread.is_alive():
            time.sleep(0.5)
    finally:
        stop_tooltip_ev.set()
        tray.stop()
        core.shutdown()
        server.should_exit = True


if __name__ == "__main__":
    main()
