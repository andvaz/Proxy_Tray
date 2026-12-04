#!/usr/bin/env python3
#
#  python -m pip install --upgrade pip
#  python -m pip install Pillow
#
#  Copyright 2026 Andrey Vazanov


import ctypes
import os
import re
import sys
import tempfile
import threading
import tkinter as tk
import urllib.request
import winreg
from ctypes import wintypes
from tkinter import ttk

from PIL import Image, ImageDraw

KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"

# === ОБНОВЛЕНИЯ: укажите свой репозиторий ===
GITHUB_RAW_URL = (
    "https://raw.githubusercontent.com/andvaz/Proxy_Tray"
    "main/proxy_tray.py"
)

# Настройки самой программы (переживают самообновление файла)
UPDATE_PROXY_REGKEY = r"Software\ProxyTray"

WM_APP_TRAY = 0x8000
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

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

TIP = "Proxy Tray: клик — вкл/выкл, правый клик — меню"
VERSION = "1.2"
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


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", ctypes.c_void_p),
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


def refresh():
    wininet = ctypes.WinDLL("wininet")
    wininet.InternetSetOptionW(None, 39, None, 0)  # SETTINGS_CHANGED
    wininet.InternetSetOptionW(None, 37, None, 0)  # REFRESH


def read_proxy():
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
        try:
            enabled = winreg.QueryValueEx(k, "ProxyEnable")[0]
            server = winreg.QueryValueEx(k, "ProxyServer")[0]
        except OSError:
            return 0, ""
        return enabled, server


def write_proxy(host, port, enabled):
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE
    ) as k:
        winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, f"{host}:{port}")
        winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, enabled)
    refresh()


def read_update_proxy():
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, UPDATE_PROXY_REGKEY
        ) as k:
            return winreg.QueryValueEx(k, "UpdateProxy")[0]
    except OSError:
        return ""


def write_update_proxy(value):
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, UPDATE_PROXY_REGKEY
    ) as k:
        winreg.SetValueEx(k, "UpdateProxy", 0, winreg.REG_SZ, value)


def run_dialog(build_ui):
    """Открывает диалог в отдельном потоке, чтобы не мешать циклу
    сообщений иконки. build_ui(root, top) создаёт содержимое."""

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
    """
    Одно окно с двумя полями: Адрес и Порт.
    Возвращает (host, port) или (None, None), если отменили.
    """
    result = {"host": None, "port": None}

    def build_ui(root, top):
        top.title("Настройки прокси")

        tk.Label(top, text="Адрес прокси:").pack(
            pady=(15, 5), padx=15, anchor="w"
        )
        entry_host = ttk.Entry(top, width=30)
        entry_host.insert(0, current_host)
        entry_host.pack(padx=15)

        tk.Label(top, text="Порт прокси:").pack(
            pady=(10, 5), padx=15, anchor="w"
        )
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
        ttk.Button(frame_buttons, text="OK", command=on_ok).pack(
            side="left", padx=(0, 10)
        )
        ttk.Button(frame_buttons, text="Отмена", command=on_cancel).pack(
            side="left"
        )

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
    """Окно «О программе»."""
    enabled, _ = read_proxy()

    def build_ui(root, top):
        top.title("О программе")

        img = Image.new("RGB", (48, 48), "green" if enabled else "gray")
        ImageDraw.Draw(img).ellipse([8, 8, 40, 40], fill="white")
        photo = tk.PhotoImage(file=_png_to_temp(img))
        label_icon = tk.Label(top, image=photo)
        label_icon.image = photo
        label_icon.pack(pady=(15, 5))

        tk.Label(
            top, text=f"Proxy Tray {VERSION}",
            font=("", 12, "bold"),
        ).pack(pady=(0, 10))

        tk.Label(top, text=ABOUT_TEXT, justify="left", wraplength=380).pack(
            padx=20
        )

        ttk.Button(top, text="Закрыть", command=root.destroy).pack(
            pady=(15, 15)
        )

        top.bind("<Return>", lambda e: root.destroy())
        top.bind("<Escape>", lambda e: root.destroy())
        top.close_handler = root.destroy
        center_window(top)
        top.grab_set()

    run_dialog(build_ui)


# ======================== ОБНОВЛЕНИЯ ========================

def version_tuple(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except (ValueError, AttributeError):
        return (0,)


def fetch_remote_script(proxy=""):
    """Скачивает файл с GitHub. Прокси задаётся явно и не зависит
    от системных настроек: пустая строка — прямое соединение."""
    if proxy:
        url = proxy if "://" in proxy else "http://" + proxy
        handler = urllib.request.ProxyHandler({"http": url, "https": url})
    else:
        handler = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(handler)
    req = urllib.request.Request(
        GITHUB_RAW_URL, headers={"User-Agent": "ProxyTray-Updater"}
    )
    with opener.open(req, timeout=10) as r:
        return r.read().decode("utf-8")


def parse_version(text):
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else None


def script_path():
    return os.path.abspath(sys.argv[0])


def do_update(new_text):
    """Сохраняет новую версию на место текущего файла и перезапускается."""
    tmp = script_path() + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new_text)
    os.replace(tmp, script_path())
    notify(NIM_DELETE, None)
    os.execl(sys.executable, sys.executable, script_path())


def show_update_check():
    """Диалог проверки обновлений с полем прокси."""
    saved = read_update_proxy()
    state = {"go": False, "proxy": saved}

    def build_ui(root, top):
        top.title("Проверка обновлений")

        tk.Label(
            top, text=f"Текущая версия: {VERSION}",
            justify="left",
        ).pack(pady=(15, 5), padx=15, anchor="w")

        tk.Label(
            top,
            text="Прокси для проверки обновлений\n"
                 "(host:port, пусто — напрямую):",
            justify="left",
        ).pack(pady=(5, 5), padx=15, anchor="w")

        entry = ttk.Entry(top, width=30)
        entry.insert(0, saved)
        entry.pack(padx=15)

        def on_check(event=None):
            state["go"] = True
            state["proxy"] = entry.get().strip()
            root.destroy()

        def on_cancel(event=None):
            root.destroy()

        top.close_handler = on_cancel

        frame = tk.Frame(top)
        frame.pack(pady=15)
        ttk.Button(frame, text="Проверить", command=on_check).pack(
            side="left", padx=(0, 10)
        )
        ttk.Button(frame, text="Отмена", command=on_cancel).pack(
            side="left"
        )

        top.bind("<Return>", on_check)
        top.bind("<Escape>", on_cancel)
        center_window(top)
        top.grab_set()
        entry.focus_set()

    run_dialog(build_ui)
    if not state["go"]:
        return

    proxy = state["proxy"]
    write_update_proxy(proxy)

    status = {"text": None, "remote": None, "error": None}
    try:
        status["text"] = fetch_remote_script(proxy)
        status["remote"] = parse_version(status["text"])
    except Exception as e:
        status["error"] = str(e)

    if status["error"]:
        def build_err(root, top):
            top.title("Обновление")
            tk.Label(
                top,
                text="Не удалось получить данные с GitHub.\n\n"
                     f"{status['error']}\n\n"
                     "Если GitHub недоступен напрямую — укажите прокси "
                     "в поле проверки обновлений.",
                justify="left", wraplength=360,
            ).pack(pady=15, padx=20)
            ttk.Button(top, text="Закрыть", command=root.destroy).pack(
                pady=(0, 15)
            )
            top.close_handler = root.destroy
            center_window(top)
        run_dialog(build_err)
        return

    remote = status["remote"]
    if not remote:
        def build_bad(root, top):
            top.title("Обновление")
            tk.Label(
                top, text="Не удалось прочитать версию из файла на GitHub.",
                justify="left",
            ).pack(pady=15, padx=20)
            ttk.Button(top, text="Закрыть", command=root.destroy).pack(
                pady=(0, 15)
            )
            top.close_handler = root.destroy
            center_window(top)
        run_dialog(build_bad)
        return

    newer = version_tuple(remote) > version_tuple(VERSION)

    def build_result(root, top):
        top.title("Проверка обновлений")
        if newer:
            tk.Label(
                top,
                text=f"Доступна новая версия.\n\n"
                     f"Текущая: {VERSION}\n"
                     f"На GitHub: {remote}\n\n"
                     f"Обновить файл\n{script_path()}?",
                justify="left", wraplength=380,
            ).pack(pady=15, padx=20)

            def on_update():
                root.destroy()
                try:
                    do_update(status["text"])
                except OSError as e:
                    def build_fail(r2, t2):
                        t2.title("Обновление")
                        tk.Label(
                            t2,
                            text="Не удалось заменить файл:\n"
                                 f"{e}\n\n"
                                 "Закройте экземпляры программы и повторите.",
                            justify="left", wraplength=360,
                        ).pack(pady=15, padx=20)
                        ttk.Button(t2, text="Закрыть", command=r2.destroy).pack(
                            pady=(0, 15)
                        )
                        t2.close_handler = r2.destroy
                        center_window(t2)
                    run_dialog(build_fail)

            frame = tk.Frame(top)
            frame.pack(pady=(0, 15))
            ttk.Button(frame, text="Обновить", command=on_update).pack(
                side="left", padx=(0, 10)
            )
            ttk.Button(frame, text="Отмена", command=root.destroy).pack(
                side="left"
            )
            top.bind("<Escape>", lambda e: root.destroy())
            top.close_handler = root.destroy
        else:
            tk.Label(
                top,
                text=f"У вас последняя версия: {VERSION}.",
                justify="left",
            ).pack(pady=20, padx=25)
            ttk.Button(top, text="Закрыть", command=root.destroy).pack(
                pady=(0, 15)
            )
            top.bind("<Return>", lambda e: root.destroy())
            top.close_handler = root.destroy
        center_window(top)
        top.grab_set()

    run_dialog(build_result)

# ====================== КОНЕЦ БЛОКА ОБНОВЛЕНИЙ ======================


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
    data.hIcon = hicon
    data.szTip = TIP
    shell32.Shell_NotifyIconW(cmd, ctypes.byref(data))


def update_tray():
    enabled, _ = read_proxy()
    notify(NIM_MODIFY, ICON_ON if enabled else ICON_OFF)


def show_menu():
    menu = user32.CreatePopupMenu()
    user32.AppendMenuW(menu, MF_STRING, 1, "Включить/выключить прокси")
    user32.AppendMenuW(menu, MF_STRING, 2, "Сменить адрес и порт")
    user32.AppendMenuW(menu, MF_SEPARATOR, 0, "")
    user32.AppendMenuW(menu, MF_STRING, 5, "Проверить обновления")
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
    elif cmd == 5:
        show_update_check()
    elif cmd == 4:
        show_about()
    elif cmd == 3:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def on_toggle():
    enabled, server = read_proxy()
    if not enabled and not server:
        host, port = ask_host_port_combined("127.0.0.1", "8080")
        if not host or not port:
            return
        write_proxy(host, port, 1)
    else:
        host, _, port = server.partition(":")
        write_proxy(host, port, 0 if enabled else 1)
    update_tray()


def on_change():
    _, server = read_proxy()
    host, _, port = server.partition(":")
    if not host:
        host = "127.0.0.1"
    if not port:
        port = "8080"

    new_host, new_port = ask_host_port_combined(host, port)
    if not new_host or not new_port:
        return
    write_proxy(new_host, new_port, 1)
    update_tray()


def wnd_proc(h, msg, wparam, lparam):
    if msg == WM_APP_TRAY:
        if (lparam & 0xFFFF) in (WM_LBUTTONUP, WM_RBUTTONUP):
            show_menu()
        return 0
    if msg == TASKBAR_CREATED:
        update_tray()
        return 0
    if msg == WM_CLOSE:
        user32.DestroyWindow(h)
        return 0
    if msg == WM_DESTROY:
        notify(NIM_DELETE, None)
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(h, msg, wparam, lparam)


def main():
    global hwnd, ICON_ON, ICON_OFF, TASKBAR_CREATED
    ICON_ON = make_hicon("green")
    ICON_OFF = make_hicon("gray")
    TASKBAR_CREATED = user32.RegisterWindowMessageW("TaskbarCreated")

    proc = WNDPROC(wnd_proc)
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.hInstance = hinst
    wc.lpszClassName = "ProxyTrayWnd"
    user32.RegisterClassW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(
        0, wc.lpszClassName, "Proxy Tray",
        0, 0, 0, 0, 0, None, None, hinst, None,
    )
    enabled, _ = read_proxy()
    notify(NIM_ADD, ICON_ON if enabled else ICON_OFF)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


main()
