"""Silent Windows desktop launcher & system tray manager for OpenKB.

Launched via ``pythonw.exe`` (no console window):
- Enforces single-instance via a Windows named mutex; re-launching when already
  running simply opens a fresh standalone App window and exits.
- Starts ``openkb-web.exe`` silently (``CREATE_NO_WINDOW``) on 127.0.0.1:7566
  unless a healthy instance is already listening.
- Opens OpenKB in Edge/Chrome standalone ``--app=`` window mode.
- Places a system tray icon with menu items to reopen, restart, open data/log
  folders, or exit cleanly (stopping the managed backend server).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from PIL import Image
import pystray

OPENKB_ROOT = Path(r"D:\OpenKB")
DESKTOP_DIR = OPENKB_ROOT / "desktop"
ICON_PATH = DESKTOP_DIR / "openkb.ico"
PNG_ICON_PATH = DESKTOP_DIR / "openkb.png"
LOG_PATH = DESKTOP_DIR / "openkb.log"
PYTHONW_EXE = OPENKB_ROOT / ".venv" / "Scripts" / "pythonw.exe"
DATA_DIR = Path(r"D:\OpenKB_Data")

HOST = "127.0.0.1"
PORT = 7566
APP_URL = f"http://{HOST}:{PORT}"
HEALTH_URL = f"{APP_URL}/api/v1/meta"

MUTEX_NAME = "Local\\OpenKB_Desktop_Launcher_Mutex"
ERROR_ALREADY_EXISTS = 183
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

BROWSER_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


def is_server_healthy(timeout: float = 1.5) -> bool:
    """Return True if the OpenKB HTTP server responds on localhost:7566."""
    for url in (HEALTH_URL, APP_URL):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                if 200 <= resp.status < 500:
                    return True
        except urllib.error.HTTPError as exc:
            # 401 still means the OpenKB server is up (token auth enabled).
            if exc.code == 401:
                return True
        except Exception:
            continue
    return False


def open_app_window() -> None:
    """Open OpenKB in a standalone browser App window (no address/tabs bar)."""
    for browser in BROWSER_CANDIDATES:
        if browser.exists():
            try:
                subprocess.Popen(
                    [str(browser), f"--app={APP_URL}"],
                    creationflags=CREATE_NO_WINDOW,
                )
                from openkb_window_icon import update_after_launch
                update_after_launch(ICON_PATH, DESKTOP_DIR / "launch_silent.vbs")
                return
            except OSError:
                continue
    webbrowser.open(APP_URL)


def show_error_box(title: str, message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    except Exception:
        pass


class OpenKBLauncher:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_file = None
        self._tray: pystray.Icon | None = None

    def _start_server_locked(self) -> bool:
        """Start openkb-web.exe if not already running. Caller holds self._lock."""
        if self._proc is not None and self._proc.poll() is None:
            return True
        if is_server_healthy(timeout=1.0):
            return True

        DESKTOP_DIR.mkdir(parents=True, exist_ok=True)
        self._close_log_locked()
        self._log_file = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        self._log_file.write(
            f"\n--- OpenKB started at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n"
        )

        env = os.environ.copy()
        git_cmd = r"C:\Program Files\Git\cmd"
        if Path(git_cmd).exists() and git_cmd.lower() not in env.get("PATH", "").lower():
            env["PATH"] = f"{git_cmd};{env.get('PATH', '')}"

        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0

        self._proc = subprocess.Popen(
            [str(PYTHONW_EXE), "-m", "openkb.api", "--host", HOST, "--port", str(PORT)],
            cwd=str(OPENKB_ROOT),
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            env=env,
            startupinfo=si,
            creationflags=CREATE_NO_WINDOW,
        )
        return True

    def _close_log_locked(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None

    def _stop_server_locked(self) -> None:
        """Stop the managed openkb-web process cleanly. Caller holds self._lock."""
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        creationflags=CREATE_NO_WINDOW,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                    )
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._close_log_locked()

    @staticmethod
    def _port_listener_pids() -> set[int]:
        res = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            creationflags=CREATE_NO_WINDOW,
            capture_output=True,
            text=True,
            timeout=5,
        )
        pids: set[int] = set()
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1].endswith(f":{PORT}") and parts[3] == "LISTENING":
                if parts[4].isdigit() and int(parts[4]) > 0 and int(parts[4]) != os.getpid():
                    pids.add(int(parts[4]))
        return pids

    @staticmethod
    def _process_info(pid: int) -> tuple[str, str]:
        """Return (image name, command line) for ``pid`` via CIM; empty on failure."""
        try:
            res = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                    f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; "
                    "if ($p) { $p.Name; $p.CommandLine }",
                ],
                creationflags=CREATE_NO_WINDOW,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            lines = res.stdout.splitlines()
            name = lines[0].strip() if lines else ""
            cmd = "\n".join(lines[1:]).strip()
            return name, cmd
        except Exception:
            return "", ""

    @staticmethod
    def _is_openkb_process(cmdline: str) -> bool:
        low = cmdline.lower()
        return str(OPENKB_ROOT).lower() in low and (
            "openkb.api" in low or "openkb-web" in low
        )

    def _kill_port_holders(self) -> list[str]:
        """Free PORT from *orphaned OpenKB* servers only.

        Kills a listener only when its command line proves it is an OpenKB
        backend from this install. Any other program on the port is left
        alone and returned as ``"name (PID n)"`` so the caller can tell the
        user instead of silently killing someone else's software.
        """
        foreign: list[str] = []
        try:
            for pid in self._port_listener_pids():
                name, cmd = self._process_info(pid)
                if self._is_openkb_process(cmd):
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        creationflags=CREATE_NO_WINDOW,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                    )
                else:
                    foreign.append(f"{name or '未知程序'} (PID {pid})")
        except Exception:
            pass
        return foreign

    def ensure_server_ready(self, wait_seconds: float = 30.0) -> bool:
        with self._lock:
            self._start_server_locked()
            proc = self._proc

        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if is_server_healthy(timeout=1.0):
                return True
            if proc is not None and proc.poll() is not None:
                return False
            time.sleep(0.35)
        return is_server_healthy(timeout=1.0)

    def _on_open_app(self, _icon=None, _item=None) -> None:
        def _worker() -> None:
            if not is_server_healthy(timeout=1.0):
                if not self.ensure_server_ready():
                    show_error_box(
                        "OpenKB 启动失败",
                        f"后台服务未能在端口 {PORT} 启动，请查看日志：\n{LOG_PATH}",
                    )
                    return
            open_app_window()

        threading.Thread(target=_worker, daemon=True).start()

    def _on_open_browser(self, _icon=None, _item=None) -> None:
        def _worker() -> None:
            if not is_server_healthy(timeout=1.0):
                self.ensure_server_ready()
            webbrowser.open(APP_URL)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_restart(self, icon: pystray.Icon, _item=None) -> None:
        def _worker() -> None:
            with self._lock:
                self._stop_server_locked()
                foreign = self._kill_port_holders()
            if foreign:
                show_error_box(
                    "OpenKB 端口被占用",
                    f"端口 {PORT} 正被其他程序占用：\n"
                    + "\n".join(foreign)
                    + "\n\n为避免误关，OpenKB 没有结束它。请先关闭该程序后再重启 OpenKB。",
                )
                return
            time.sleep(0.5)
            ok = self.ensure_server_ready()
            try:
                if ok:
                    icon.notify("OpenKB 后台服务已重启完成。", "OpenKB")
                else:
                    icon.notify(f"重启失败，请查看日志：{LOG_PATH}", "OpenKB")
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_open_data_dir(self, _icon=None, _item=None) -> None:
        target = DATA_DIR if DATA_DIR.exists() else OPENKB_ROOT
        try:
            os.startfile(str(target))
        except Exception:
            pass

    def _on_open_log(self, _icon=None, _item=None) -> None:
        if not LOG_PATH.exists():
            LOG_PATH.write_text("暂无日志记录。\n", encoding="utf-8")
        try:
            os.startfile(str(LOG_PATH))
        except Exception:
            pass

    def _on_quit(self, icon: pystray.Icon, _item=None) -> None:
        with self._lock:
            self._stop_server_locked()
        icon.stop()

    def _load_tray_image(self) -> Image.Image:
        if PNG_ICON_PATH.exists():
            return Image.open(PNG_ICON_PATH).convert("RGBA")
        if ICON_PATH.exists():
            return Image.open(ICON_PATH).convert("RGBA")
        return Image.new("RGBA", (64, 64), (37, 99, 235, 255))

    def run(self) -> None:
        # Boot server in background and pop up the standalone window once ready.
        def _initial_boot() -> None:
            if self.ensure_server_ready():
                open_app_window()
            else:
                show_error_box(
                    "OpenKB 启动失败",
                    f"后台服务启动超时或异常退出，请查看日志：\n{LOG_PATH}",
                )

        threading.Thread(target=_initial_boot, daemon=True).start()

        menu = pystray.Menu(
            pystray.MenuItem("打开 OpenKB 窗口", self._on_open_app, default=True),
            pystray.MenuItem("在默认浏览器中打开", self._on_open_browser),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("重启后台服务", self._on_restart),
            pystray.MenuItem("打开知识库文件夹", self._on_open_data_dir),
            pystray.MenuItem("查看运行日志", self._on_open_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 OpenKB", self._on_quit),
        )
        self._tray = pystray.Icon(
            "OpenKB",
            self._load_tray_image(),
            "OpenKB 知识库工作台 (127.0.0.1:7566)",
            menu,
        )
        self._tray.run()


def main() -> None:
    kernel32 = ctypes.windll.kernel32
    mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    already_running = kernel32.GetLastError() == ERROR_ALREADY_EXISTS

    if already_running:
        # Launcher is already active in the system tray: just open the App window.
        open_app_window()
        if mutex:
            kernel32.CloseHandle(mutex)
        return

    try:
        OpenKBLauncher().run()
    finally:
        if mutex:
            kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
