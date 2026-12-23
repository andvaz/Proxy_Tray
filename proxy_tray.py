#!/usr/bin/env python3
#
#  python -m pip install --upgrade pip
#  python -m pip install Pillow
#
#  Copyright 2026 Andrey Vazanov

import ctypes
import os
import tempfile
import threading
import tkinter as tk
import winreg
from ctypes import wintypes
from tkinter import ttk

from PIL import Image, ImageDraw

KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
UPDATE_PROXY_REGKEY = r"Software\ProxyTray"
MUTEX_NAME = "Local\\ProxyTray_SingleInstance_Mutex"
ERROR_ALREADY_EXISTS = 183

WM_APP_TRAY = 0x8000
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

TIMER_ID = 1
TIMER_INTERVAL_MS = 2000

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT,
    wintypes.WPARAM, wintypes.LPARAM,
)

user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = (
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
)
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = (
    wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = (
    wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR,
)

TIP = "Proxy Tray: клик — вкл/выкл, правый клик — меню"
VERSION = "1.3"
AUTHOR = "Andrey Vazanov"
ABOUT_TEXT = (
    "Небольшая утилита для быстрого включения и выключения "
    "системного прокси в Windows 10 — без захода в «Параметры → "
    "Сеть и Интернет → Прокси».\n\n"
    "Левый клик по значку в трее — включить или выключить прокси, "
    "правый клик — это меню.\n\n"
    f"Автор: {AUTHOR}\n\n"
    "Программа создана для личного использования и распространяется "
    "как есть (as is), без каких-либо гарантий. Автор не несёт "
    "ответственности за любой прямой или косвенный ущерб, сбои, "
    "потерю данных или иные последствия, возникшие в результате "
    "использования программы. Используйте на свой риск."
)

hwnd = None
ICON_ON = ICON_OFF = None
TASKBAR_CREATED = 0
_wndproc_ref = None
_mutex_handle = None
_last_state = None


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("unionVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_ubyte * 16),
    ]


def ensure_single_instance():
    global _mutex_handle
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _mutex_handle = handle
    return True


def refresh():
    wininet = ctypes.WinDLL("wininet")
    wininet.InternetSetOptionW(None, 39, None, 0)  # SETTINGS_CHANGED
    wininet.InternetSetOptionW(None, 37, None, 0)  # REFRESH


def read_proxy():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            try:
                enabled = bool(winreg.QueryValueEx(k, "ProxyEnable")[0])
            except OSError:
                enabled = False
            try:
                server = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "")
            except OSError:
                server = ""
            return enabled, server
    except OSError:
        return False, ""


def write_proxy(host, port, enabled):
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE
    ) as k:
        if host and port:
            winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, f"{host}:{port}")
        winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1 if enabled else 0)
    refresh()


def run_dialog(build_ui):
    def worker():
        root = tk.Tk()
        root.withdraw()
        top = tk.Toplevel(root)
        top.resizable(False, False)
        build_ui(root, top)
        top.protocol("WM_DELETE_WINDOW", top.close_handler)
        root.mainloop()

    t = threading.Thread(target=worker)
    t.start()
    t.join()


def center_window(top):
    top.update_idletasks()
    w, h = top.winfo_reqwidth(), top.winfo_reqheight()
    x = (top.winfo_screenwidth() - w) // 2
    y = (top.winfo_screenheight() - h) // 2
    top.geometry(f"+{x}+{y}")


def ask_host_port_combined(current_host, current_port):
    result = {"host": None, "port": None}

    def build_ui(root, top):
        top.title("Настройки прокси")

        tk.Label(top, text="Адрес прокси:").pack(pady=(15, 5), padx=15, anchor="w")
        entry_host = ttk.Entry(top, width=30)
        entry_host.insert(0, current_host)
        entry_host.pack(padx=15)

        tk.Label(top, text="Порт прокси:").pack(pady=(10, 5), padx=15, anchor="w")
        entry_port = ttk.Entry(top, width=30)
        entry_port.insert(0, current_port)
        entry_port.pack(padx=15)

        frame_buttons = tk.Frame(top)
        frame_buttons.pack(pady=15)

        def on_ok(event=None):
            result["host"] = entry_host.get().strip()
            result["port"] = entry_port.get().strip()
            root.destroy()

        def on_cancel(event=None):
            root.destroy()

        top.close_handler = on_cancel
        ttk.Button(frame_buttons, text="OK", command=on_ok).pack(side="left", padx=(0, 10))
        ttk.Button(frame_buttons, text="Отмена", command=on_cancel).pack(side="left")

        top.bind("<Return>", on_ok)
        top.bind("<Escape>", on_cancel)
        center_window(top)
        top.grab_set()
        entry_host.focus_set()

    run_dialog(build_ui)
    return result["host"], result["port"]


def _png_to_temp(img):
    path = os.path.join(tempfile.gettempdir(), "proxy_tray_about.png")
    img.save(path, format="PNG")
    return path


def show_about():
    enabled, _ = read_proxy()

    def build_ui(root, top):
        top.title("О программе")

        img = Image.new("RGB", (48, 48), "green" if enabled else "gray")
        ImageDraw.Draw(img).ellipse([8, 8, 40, 40], fill="white")
        photo = tk.PhotoImage(file=_png_to_temp(img))
        label_icon = tk.Label(top, image=photo)
        label_icon.image = photo
        label_icon.pack(pady=(15, 5))

        tk.Label(top, text=f"Proxy Tray {VERSION}", font=("", 12, "bold")).pack(pady=(0, 10))
        tk.Label(top, text=ABOUT_TEXT, justify="left", wraplength=380).pack(padx=20)
        ttk.Button(top, text="Закрыть", command=root.destroy).pack(pady=(15, 15))

        top.bind("<Return>", lambda e: root.destroy())
        top.bind("<Escape>", lambda e: root.destroy())
        top.close_handler = root.destroy
        center_window(top)
        top.grab_set()

    run_dialog(build_ui)


def make_hicon(color):
    img = Image.new("RGB", (32, 32), color)
    ImageDraw.Draw(img).ellipse([6, 6, 26, 26], fill="white")
    path = os.path.join(tempfile.gettempdir(), f"proxy_tray_{color}.ico")
    img.save(path, format="ICO")
    return user32.LoadImageW(None, path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)


def notify(cmd, hicon):
    data = NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    data.hWnd = hwnd
    data.uID = 1
    data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    data.uCallbackMessage = WM_APP_TRAY
    data.hIcon = hicon or 0
    data.szTip = TIP
    shell32.Shell_NotifyIconW(cmd, ctypes.byref(data))


def update_tray(cmd=NIM_MODIFY, force=False):
    global _last_state
    enabled, _ = read_proxy()
    if not force and cmd == NIM_MODIFY and enabled == _last_state:
        return
    _last_state = enabled
    notify(cmd, ICON_ON if enabled else ICON_OFF)


def show_menu():
    menu = user32.CreatePopupMenu()
    user32.AppendMenuW(menu, MF_STRING, 1, "Включить/выключить прокси")
    user32.AppendMenuW(menu, MF_STRING, 2, "Сменить адрес и порт")
    user32.AppendMenuW(menu, MF_SEPARATOR, 0, "")
    user32.AppendMenuW(menu, MF_STRING, 4, "О программе")
    user32.AppendMenuW(menu, MF_STRING, 3, "Выход")
    user32.SetMenuDefaultItem(menu, 0, True)
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.SetForegroundWindow(hwnd)
    cmd = user32.TrackPopupMenu(
        menu, TPM_RIGHTBUTTON | TPM_RETURNCMD,
        pt.x, pt.y, 0, hwnd, None,
    )
    user32.DestroyMenu(menu)
    user32.PostMessageW(hwnd, WM_NULL, 0, 0)
    if cmd == 1:
        on_toggle()
    elif cmd == 2:
        on_change()
    elif cmd == 4:
        show_about()
    elif cmd == 3:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def on_toggle():
    enabled, server = read_proxy()
    host, _, port = server.partition(":")
    if not enabled and (not host or not port):
        host, port = ask_host_port_combined(host or "127.0.0.1", port or "8080")
        if not host or not port:
            return
        write_proxy(host, port, True)
    else:
        write_proxy(host, port, not enabled)
    update_tray(force=True)


def on_change():
    _, server = read_proxy()
    host, _, port = server.partition(":")
    host = host or "127.0.0.1"
    port = port or "8080"

    new_host, new_port = ask_host_port_combined(host, port)
    if not new_host or not new_port:
        return
    write_proxy(new_host, new_port, True)
    update_tray(force=True)


def wnd_proc(h, msg, wparam, lparam):
    if msg == WM_APP_TRAY:
        event = lparam & 0xFFFF
        if event == WM_LBUTTONUP:
            on_toggle()
        elif event == WM_RBUTTONUP:
            show_menu()
        return 0
    if msg == TASKBAR_CREATED:
        update_tray(cmd=NIM_ADD, force=True)
        return 0
    if msg == WM_TIMER and wparam == TIMER_ID:
        update_tray()
        return 0
    if msg == WM_CLOSE:
        user32.KillTimer(h, TIMER_ID)
        user32.DestroyWindow(h)
        return 0
    if msg == WM_DESTROY:
        notify(NIM_DELETE, None)
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(h, msg, wparam, lparam)


def main():
    global hwnd, ICON_ON, ICON_OFF, TASKBAR_CREATED, _wndproc_ref

    if not ensure_single_instance():
        return

    ICON_ON = make_hicon("green")
    ICON_OFF = make_hicon("gray")
    TASKBAR_CREATED = user32.RegisterWindowMessageW("TaskbarCreated")

    _wndproc_ref = WNDPROC(wnd_proc)
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.lpfnWndProc = _wndproc_ref
    wc.hInstance = hinst
    wc.lpszClassName = "ProxyTrayWnd"
    user32.RegisterClassW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(
        0, wc.lpszClassName, "Proxy Tray",
        0, 0, 0, 0, 0, None, None, hinst, None,
    )
    update_tray(cmd=NIM_ADD, force=True)
    user32.SetTimer(hwnd, TIMER_ID, TIMER_INTERVAL_MS, None)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    main()
