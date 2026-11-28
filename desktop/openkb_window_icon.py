"""Set the Windows taskbar identity of the local OpenKB browser app window."""

from pathlib import Path
import subprocess
import time

import pythoncom
import win32api
import win32con
import win32gui
from win32com.propsys import propsys, pscon

APP_ID = "OpenKB.Studio.Desktop"
BROWSER_IDS = {"MSEdge.127.0.0.1_/", "Chrome.127.0.0.1_/", APP_ID}


def apply_window_icon(icon_path: Path, launcher: Path) -> int:
    windows = []
    win32gui.EnumWindows(lambda hwnd, _: windows.append(hwnd), None)
    updated = 0
    for hwnd in windows:
        try:
            if (win32gui.GetWindowText(hwnd) != "OpenKB Studio"
                    or win32gui.GetClassName(hwnd) != "Chrome_WidgetWin_1"):
                continue
            store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
            current_id = store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
            if current_id == APP_ID or current_id not in BROWSER_IDS:
                continue
            command = subprocess.list2cmdline(["wscript.exe", str(launcher)])
            for key, value in (
                (pscon.PKEY_AppUserModel_RelaunchCommand, command),
                (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, "OpenKB Studio"),
                (pscon.PKEY_AppUserModel_RelaunchIconResource, f"{icon_path},0"),
                (pscon.PKEY_AppUserModel_ID, APP_ID),
            ):
                store.SetValue(key, propsys.PROPVARIANTType(value))
            store.Commit()
            for kind, size in ((0, 32), (1, 48)):
                icon = win32gui.LoadImage(0, str(icon_path), win32con.IMAGE_ICON, size, size,
                                          win32con.LR_LOADFROMFILE | win32con.LR_SHARED)
                win32gui.SendMessageTimeout(hwnd, win32con.WM_SETICON, kind, icon,
                                            win32con.SMTO_ABORTIFHUNG, 1000)
            if win32gui.IsWindowVisible(hwnd):
                mode = win32gui.GetWindowPlacement(hwnd)[1]
                show = {win32con.SW_SHOWMINIMIZED: win32con.SW_SHOWMINNOACTIVE,
                        win32con.SW_SHOWMAXIMIZED: win32con.SW_SHOWMAXIMIZED}.get(mode, win32con.SW_SHOWNA)
                win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
                win32gui.ShowWindow(hwnd, show)
            updated += 1
        except (win32api.error, pythoncom.com_error):
            continue
    return updated


def update_after_launch(icon_path: Path, launcher: Path) -> None:
    # Chromium creates the native window before assigning its app identity.
    pythoncom.CoInitialize()
    try:
        for _ in range(15):
            time.sleep(0.4)
            if apply_window_icon(icon_path, launcher):
                return
    finally:
        pythoncom.CoUninitialize()
