"""Everything that talks to Windows: the dictation key, typing into other apps, start with Windows."""
import ctypes
import ctypes.wintypes as w
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import winreg

from .own import KeyGestures

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

user32.SystemParametersInfoW.argtypes = [w.UINT, w.UINT, w.LPVOID, w.UINT]
user32.SystemParametersInfoW.restype = w.BOOL


class _HighContrast(ctypes.Structure):
    _fields_ = [("size", w.UINT), ("flags", w.DWORD), ("scheme", w.LPWSTR)]


def animations_enabled():
    enabled = w.BOOL()
    return bool(user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0) and enabled.value)


def transparency_enabled():
    contrast = _HighContrast(ctypes.sizeof(_HighContrast))
    if not user32.SystemParametersInfoW(0x42, contrast.size, ctypes.byref(contrast), 0) or contrast.flags & 1:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
    except FileNotFoundError:
        return True  # Windows default
    except OSError:
        return False


def backdrop(hwnd, dark):
    """Apply the system material to a framed HWND, or restore its solid client area."""
    try:
        dwm = ctypes.WinDLL("dwmapi")
        attr, extend = dwm.DwmSetWindowAttribute, dwm.DwmExtendFrameIntoClientArea
        composition = dwm.DwmIsCompositionEnabled
    except (OSError, AttributeError):
        return False
    margins = ctypes.c_int * 4
    attr.argtypes = [w.HWND, w.DWORD, w.LPCVOID, w.DWORD]; attr.restype = w.LONG
    extend.argtypes = [w.HWND, ctypes.POINTER(margins)]; extend.restype = w.LONG
    composition.argtypes = [ctypes.POINTER(w.BOOL)]; composition.restype = w.LONG

    def set_(name, number):
        value = ctypes.c_int(number)
        return attr(hwnd, name, ctypes.byref(value), ctypes.sizeof(value)) == 0

    set_(20, dark)
    enabled = w.BOOL()
    # Transient Window (3) is Desktop Acrylic. Unsupported systems use the solid client.
    if (transparency_enabled() and composition(ctypes.byref(enabled)) == 0 and enabled.value
            and set_(38, 3) and extend(hwnd, margins(-1, -1, -1, -1)) == 0):
        return True
    set_(38, 1)
    extend(hwnd, margins())
    return False

KEYS = {"Right Ctrl": 0xA3, "Right Alt": 0xA5, "F8": 0x77, "F9": 0x78, "Pause": 0x13}
_EXTRA_KEYS = {
    "Left Ctrl": 0xA2,
    "Left Alt": 0xA4,
    "Insert": 0x2D,
    "Scroll Lock": 0x91,
    "Menu key": 0x5D,
    **{f"F{n}": 0x6F + n for n in range(1, 25) if n not in (1, 5, 11, 12)},
}
MOUSE_KEYS = {"Middle mouse button": 4, "Mouse button 4": 5, "Mouse button 5": 6}
MOUSE_VKS = {v: k for k, v in MOUSE_KEYS.items()}
PAIR_MODS = {
    "Ctrl": (0xA2, 0xA3),
    "Alt": (0xA4, 0xA5),
    "Shift": (0xA0, 0xA1),
    "Win": (0x5B, 0x5C),
}
MOD_FAMILY = {vk: name for name, vks in PAIR_MODS.items() for vk in vks}
PAIR_KEYS = {
    "Ctrl+Win": ("Ctrl", "Win"),
    "Ctrl+Shift": ("Ctrl", "Shift"),
    "Alt+Win": ("Alt", "Win"),
    "Shift+Win": ("Shift", "Win"),
}
COMMAND_KEYS = ("Right Alt", "F8", "F9", "Pause", "Insert", "Menu key", *MOUSE_KEYS)  # held for a voice command
_PAIR_BY_SET = {frozenset(v): k for k, v in PAIR_KEYS.items()}
_ALL_KEYS = {**KEYS, **_EXTRA_KEYS, **MOUSE_KEYS, **PAIR_KEYS}
_KEY_BY_VK = {v: k for k, v in {**KEYS, **_EXTRA_KEYS}.items()}
_BAD_FUNCTION_VKS = {0x70, 0x74, 0x7A, 0x7B}  # F1, F5, F11, F12
_TYPING_VKS = {0x20, 0x0D, *range(0x30, 0x3A), *range(0x41, 0x5B)}
MODIFIERS = (0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C)
NO_LETTERS = {0x14, 0x2C, 0x90, 0x91, *range(0xA6, 0xB8)}  # Caps Lock, Print Screen, volume, media: they leave text and caret alone
SHORTCUTS = {"again": "Ctrl+Alt+Z", "edit": "Ctrl+Alt+X", "write": "Ctrl+Alt+W", "meeting": "Ctrl+Alt+N", "language": "Ctrl+Alt+L", "command": "Ctrl+Alt+C"}
HOTKEYS = {"again": 1, "edit": 2, "write": 9, "meeting": 10, "language": 11, "command": 12}
HOT_ACTIONS = {hid: action for action, hid in HOTKEYS.items()}
MOD_BITS = {0xA0: 4, 0xA1: 4, 0xA2: 2, 0xA3: 2, 0xA4: 1, 0xA5: 1}


def key_code(name):
    """Turn a dictation key name into what KeyListener uses, or None if not allowed."""
    return _ALL_KEYS.get(name) if isinstance(name, str) else None


def is_mouse_key(code):
    return type(code) is int and code in MOUSE_VKS


def is_pair_key(code):
    return isinstance(code, tuple) and len(code) == 2 and all(isinstance(p, str) and p in PAIR_MODS for p in code)


def key_held(code):
    """Is any part of this dictation key held down now?"""
    if is_pair_key(code):
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for part in code for vk in PAIR_MODS[part])
    if type(code) is int:
        return bool(user32.GetAsyncKeyState(code) & 0x8000)
    return False


def _classify_capture(mod_vks, best_fams, other_vks, released_vk):
    """Turn what was pressed during key recording into (name, problem)."""
    if other_vks and mod_vks:
        return "", "Try a single key, a modifier pair like Ctrl+Win, or a mouse button."
    if not other_vks:
        if len(best_fams) > 2:
            return "", "Use at most two modifiers, like Ctrl+Win or Ctrl+Shift."
        if len(best_fams) == 2:
            pair = _PAIR_BY_SET.get(frozenset(best_fams))
            if pair:
                return pair, ""
            if best_fams == {"Ctrl", "Alt"}:
                return "", "Ctrl+Alt is used by Windows and shortcuts. Try Ctrl+Win or Ctrl+Shift."
            return "", "That pair isn't allowed. Try Ctrl+Win, Ctrl+Shift, Alt+Win or Shift+Win."
        vk = released_vk if released_vk in MODIFIERS else next(iter(mod_vks))
        if vk in _KEY_BY_VK:
            return _KEY_BY_VK[vk], ""
        if vk in (0xA0, 0xA1):
            return "", "Shift alone switches on Filter Keys in Windows. Try Right Ctrl or a function key."
        if vk in (0x5B, 0x5C):
            return "", "Win alone opens the Start menu. Try Ctrl+Win or Alt+Win instead."
        return "", "That key can't be used for dictation. Try Right Ctrl, a function key, Ctrl+Win or a mouse button."
    vk = released_vk if released_vk in other_vks else next(iter(other_vks))
    if vk in _KEY_BY_VK:
        return _KEY_BY_VK[vk], ""
    if vk in (1, 2):
        return "", "Left and right mouse buttons are for clicking. Try the middle or a side button."
    if vk == 0x14:
        return "", "Caps Lock changes letter case. Try Scroll Lock, Insert or Right Ctrl."
    if vk in _BAD_FUNCTION_VKS:
        return "", "Apps use F1, F5, F11 and F12. Try another function key, such as F8 or F13."
    if vk in _TYPING_VKS:
        return "", "Letters, numbers, Space and Enter are for typing. Try Right Ctrl or a function key."
    return "", "That key can't be used for dictation. Try Right Ctrl, a function key, Ctrl+Win or a mouse button."


def parse_shortcut(text):
    """Turn e.g. 'Ctrl+Alt+Z' into (modifiers, vk), or None if not allowed."""
    parts = [p.strip().lower() for p in (text or "").split("+") if p.strip()]
    if len(parts) < 3:
        return None
    mods, key = 0, None
    for p in parts:
        bit = {"ctrl": 2, "control": 2, "alt": 1, "shift": 4}.get(p)
        if bit:
            if mods & bit:
                return None
            mods |= bit
        elif p in ("win", "meta", "super") or key is not None:
            return None
        else:
            key = p.upper()
    if not key or bin(mods).count("1") < 2:
        return None
    if len(key) == 1 and ("A" <= key <= "Z" or "0" <= key <= "9"):
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        vk = 0x6F + int(key[1:])
    else:
        return None
    if mods == 7 and vk in (0x31, 0x32, 0x33, 0x34):  # reserved for rewrites
        return None
    return mods, vk


def shortcut(store, action):
    """Current shortcut text for an action, or '' if switched off."""
    saved = store["shortcuts"]
    return saved[action] if action in saved else SHORTCUTS[action]


class RAWDEVICE(ctypes.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("hwnd", w.HWND)]


class RAWKEY(ctypes.Structure):  # RAWINPUTHEADER followed by RAWKEYBOARD
    _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM),
                ("make", w.USHORT), ("flags", w.USHORT), ("reserved", w.USHORT), ("vk", w.USHORT), ("message", w.UINT), ("extra", w.ULONG)]


class RAWMOUSE(ctypes.Structure):  # RAWINPUTHEADER followed by RAWMOUSE
    _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM),
                ("flags", w.USHORT), ("_pad", w.USHORT), ("button_flags", w.USHORT), ("button_data", w.USHORT),
                ("raw_buttons", w.ULONG), ("last_x", w.LONG), ("last_y", w.LONG), ("extra", w.ULONG)]


class _RAWBUF(ctypes.Union):
    _fields_ = [("key", RAWKEY), ("mouse", RAWMOUSE)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND), ("hwndFocus", w.HWND), ("hwndCapture", w.HWND),
                ("hwndMenuOwner", w.HWND), ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND), ("rcCaret", w.RECT)]


user32.CreateWindowExW.restype = w.HWND
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWDEVICE), w.UINT, w.UINT]
user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, w.LPVOID, ctypes.POINTER(w.UINT), w.UINT]
user32.DefWindowProcW.argtypes, user32.DefWindowProcW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t
user32.RegisterHotKey.argtypes = [w.HWND, ctypes.c_int, w.UINT, w.UINT]
user32.UnregisterHotKey.argtypes = [w.HWND, ctypes.c_int]
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [w.POINT], w.HWND
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.SendInput.argtypes, user32.SendInput.restype = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int], w.UINT
user32.GetForegroundWindow.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes, user32.GetWindowThreadProcessId.restype = [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD
user32.GetGUIThreadInfo.argtypes = [w.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowLongW.argtypes = user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.OpenProcess.argtypes, kernel32.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
kernel32.CreateMutexW.argtypes, kernel32.CreateMutexW.restype = [w.LPVOID, w.BOOL, w.LPCWSTR], w.HANDLE
advapi32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]


def _harmless_key():
    """Windows opens the Start menu, or an app its menu bar, when Win or Alt is let go and nothing else was pressed. This key means nothing to anybody."""
    for flags in (0, 2):
        user32.keybd_event(0xE8, 0, flags, 0)


class _POWER(ctypes.Structure):
    _fields_ = [("version", w.ULONG), ("control", w.ULONG), ("state", w.ULONG)]


def full_speed():
    """On battery Windows slows down programs that aren't in front, and a dictation tool never is: finding out the language took
    3 to 12 s instead of half a second. This says that somebody is waiting for the result. -> did it work?"""
    k, how = ctypes.WinDLL("kernel32"), _POWER(1, 1, 0)  # execution speed: decided here, not slowed
    k.GetCurrentProcess.restype = w.HANDLE
    k.SetProcessInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    return bool(k.SetProcessInformation(k.GetCurrentProcess(), 4, ctypes.byref(how), ctypes.sizeof(how)))


class KeyListener:
    """Notices the dictation key. Windows sends BolType a copy of each key press after the fact (raw input), so BolType can't
    delay or block the keyboard, even when it is busy or stuck. Other keys are only compared with Esc, never stored or sent."""

    command_vk, command_since = None, 0.0  # the key for voice commands, and since when it is held

    def __init__(self, vk, on_action, shortcuts=None, command=None):
        self.command_vk = command
        self.vk, self.on_action, self.machine, self.lock = vk, on_action, KeyGestures(), threading.RLock()
        self.shortcuts, self.hwnd, self.taken = dict(shortcuts or {}), None, {}
        self.typed_since = True  # another key was pressed since the last dictation
        self.live, self.pressed_at = False, 0.0
        self.ready = self.again = False
        self.rewrites, self.write, self.meeting = [], False, False
        self.language_key, self.language_down, self.mods, self.stop_on_release = None, None, set(), False
        self.held_mods, self._pair_active = set(), False
        self._capture, self._ignore_until_up, self._mouse_on = None, set(), False
        threading.Thread(target=self._run, daemon=True, name="keys").start()

    def _register(self):
        with self.lock:
            sc = dict(self.shortcuts)
        ok, taken = {}, {}
        for action, hid in HOTKEYS.items():
            user32.UnregisterHotKey(self.hwnd, hid)
            text = sc[action] if action in sc else SHORTCUTS[action]
            parsed = parse_shortcut(text) if text else None
            if parsed:
                mods, vk = parsed
                ok[action] = bool(user32.RegisterHotKey(self.hwnd, hid, mods | 0x4000, vk))
                if not ok[action]:
                    taken[action] = True
            else:
                ok[action] = False
        self.again, self.write, self.meeting, self.taken = ok.get("again", False), ok.get("write", False), ok.get("meeting", False), taken
        self.language_key = parse_shortcut(sc.get("language", SHORTCUTS["language"])) if ok.get("language") else None

    def _sync_mouse(self):
        with self.lock:
            want = is_mouse_key(self.vk) or is_mouse_key(self.command_vk) or self._capture is not None
            hwnd = self.hwnd
        if not hwnd or want == self._mouse_on:
            return
        device = RAWDEVICE(1, 2, 0x100, hwnd) if want else RAWDEVICE(1, 2, 0x1, None)
        if user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)):
            self._mouse_on = want

    def _post_mouse(self):
        with self.lock:
            hwnd = self.hwnd
        if hwnd:
            user32.PostMessageW(hwnd, 0x8001, 0, 0)

    def _run(self):
        self.hwnd = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, w.HWND(-3), None, None, None)  # receives messages, never visible
        device = RAWDEVICE(1, 6, 0x100, self.hwnd)  # keyboards, also while another app is in front
        self.ready = bool(user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)))
        self._register()
        self._sync_mouse()
        self.rewrites = [i for i in range(4) if user32.RegisterHotKey(self.hwnd, 3 + i, 0x4007, 0x31 + i)]  # Ctrl+Shift+Alt+1 to 4
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x8000:
                self._register()
                self.on_action("shortcuts")
            if msg.message == 0x8001:
                self._sync_mouse()
            if msg.message == 0x312:
                self.hotkey(msg.wParam)
            if msg.message == 0xFF:
                self._raw(msg.lParam)
            user32.DefWindowProcW(msg.hWnd, msg.message, msg.wParam, msg.lParam)

    def hotkey(self, hid):
        with self.lock:
            if self._capture is not None:
                return
        if hid != HOTKEYS["language"]:  # only raw input can distinguish AltGr
            self.on_action(HOT_ACTIONS.get(hid, f"rewrite{hid - 3}"))

    @staticmethod
    def mouse_events(flags, data=0):
        """Turn RAWMOUSE button flags into (vk, down) pairs."""
        out = []
        if flags & 0x10:
            out.append((4, True))
        if flags & 0x20:
            out.append((4, False))
        if flags & 0x40 and data in (0, 1, 2):  # X button 1 on Windows, or 1/2 via button data
            out.append((6 if data == 2 else 5, True))
        if flags & 0x80 and data in (0, 1, 2):
            out.append((6 if data == 2 else 5, False))
        if flags & 0x100:  # X button 2 on Windows
            out.append((6, True))
        if flags & 0x200:
            out.append((6, False))
        return out

    def _raw(self, handle):
        buf, size = _RAWBUF(), w.UINT(ctypes.sizeof(_RAWBUF))
        got = user32.GetRawInputData(handle, 0x10000003, ctypes.byref(buf), ctypes.byref(size), 24)
        if got in (0, 0xFFFFFFFF, -1) or not buf.key.device:  # no device: made by a program
            return
        if buf.key.type == 1:
            key = buf.key
            if key.vk in (0, 0xFF):
                return
            self.handle(self.sided(key.vk, key.make, key.flags), not key.flags & 1)
        elif buf.mouse.type == 0:
            for vk, down in self.mouse_events(buf.mouse.button_flags, buf.mouse.button_data):
                self.handle(vk, down)

    @staticmethod
    def sided(vk, make, flags):
        """Raw input says Ctrl, Alt or Shift without the side."""
        right = bool(flags & 2)
        return {0x11: 0xA3 if right else 0xA2, 0x12: 0xA5 if right else 0xA4, 0x10: 0xA1 if make == 0x36 else 0xA0}.get(vk, vk)

    def capture(self, done):
        """Record the next key, modifier pair or mouse button instead of dictating."""
        self.capture_stop()
        with self.lock:
            cap = {"done": done, "held": set(), "seen": set(), "mod_vks": set(), "best_fams": set(), "other_vks": set()}
            timer = threading.Timer(10.0, self._finish_capture, args=(cap, "", ""))
            timer.daemon = True
            cap["timer"] = timer
            self._capture = cap
            self.stop_on_release = False
        timer.start()
        self._post_mouse()

    def capture_stop(self):
        with self.lock:
            cap = self._capture
        if cap is not None:
            self._finish_capture(cap, "", "")

    def _finish_capture(self, cap, name, problem, ignore=()):
        with self.lock:
            if self._capture is not cap:
                return
            self._capture = None
            cap["timer"].cancel()
            self._ignore_until_up.update(ignore)
            done = cap["done"]
        self._post_mouse()
        done(name, problem)

    def _capture_event(self, cap, vk, down):
        if vk == KeyGestures.ESC and down:
            cap["held"].add(vk)
            return "", "", set(cap["held"])
        if vk in MOUSE_VKS:
            if down:
                cap["held"].add(vk)
                return MOUSE_VKS[vk], "", set(cap["held"])
            return None
        if down:
            if vk in cap["held"]:
                return None
            cap["held"].add(vk)
            cap["seen"].add(vk)
            if vk in MODIFIERS:
                cap["mod_vks"].add(vk)
                fams = {MOD_FAMILY[k] for k in cap["held"] if k in MOD_FAMILY}
                if len(fams) > len(cap["best_fams"]):
                    cap["best_fams"] = fams
            else:
                cap["other_vks"].add(vk)
            return None
        if vk not in cap["seen"]:
            return None  # already held before recording started
        cap["held"].discard(vk)
        name, problem = _classify_capture(cap["mod_vks"], cap["best_fams"], cap["other_vks"], vk)
        return name, problem, set(cap["held"])

    def _pair_down(self):
        return all(any(k in self.held_mods for k in PAIR_MODS[part]) for part in self.vk)

    def _trigger_dictation(self, down, stop_bit):
        now = time.monotonic()
        if down:
            self.pressed_at = now
            if stop_bit and self.machine.running:  # may also be the first key of the language shortcut: wait until it is let go
                self.stop_on_release = True
                return []
        late, self.stop_on_release = self.stop_on_release and not down, False
        if late:
            return self.machine.press(True, now) + self.machine.press(False, now)
        steps = self.machine.press(down, now)
        if down or len(steps) != 1:
            return steps
        return {"discard": ["tap"], "stop": ["stop_short"] if now - self.pressed_at < 0.4 else steps}[steps[0]]

    def _command(self, vk, down):
        """The key for voice commands -> actions, or None when this press has nothing to do with it."""
        if self.command_vk is None:
            return None
        if vk == self.command_vk:
            if self.command_since:
                if down:
                    return []  # the keyboard repeats it
                held, self.command_since = time.monotonic() - self.command_since, 0.0
                return ["command_up" if held >= 0.4 else "command_tap"]
            used = vk == self.vk or is_pair_key(self.vk) and MOD_FAMILY.get(vk) in self.vk
            others = self.held_mods - {vk, *([0xA2] if vk == 0xA5 else [])}  # AltGr comes with a Left Ctrl of its own
            if not down or used or others or self.machine.running:
                return None
            self.command_since = time.monotonic()
            if MOD_FAMILY.get(vk) == "Alt":
                _harmless_key()
            return ["command_down"]
        if self.command_since and down and vk != 0xA2:  # it was for a letter or a shortcut
            self.command_since = 0.0
            self.on_action("command_off")
        return None

    def _handle_normal(self, vk, down, bit):
        required, letter = self.language_key or (0, None)
        altgr = 0xA2 in self.mods and 0xA5 in self.mods and 0xA4 not in self.mods
        if vk == self.language_down:
            if not down:
                self.language_down = None
            return []
        if down and vk == letter and not altgr and sum({MOD_BITS[k] for k in self.mods}) == required:
            self.language_down = vk
            self.stop_on_release = False
            return ["language"]
        if is_pair_key(self.vk):
            if MOD_FAMILY.get(vk) in self.vk:
                active = self._pair_down()
                if active == self._pair_active:
                    return []
                self._pair_active = active
                if active:
                    _harmless_key()
                return self._trigger_dictation(active, 0)
            is_mod = vk in MODIFIERS
            if down and not is_mod:
                self.stop_on_release = False
            actions = [] if is_mod or altgr and vk != KeyGestures.ESC else self.machine.other_key(vk, down)
            if down and vk not in MODIFIERS and vk not in NO_LETTERS and vk not in MOUSE_VKS and not (vk == KeyGestures.ESC and actions == ["discard"] and getattr(self, "live", False)):
                self.typed_since = True
            return actions
        if vk == self.vk:
            return self._trigger_dictation(down, required & bit)
        if down and not bit:
            self.stop_on_release = False
        actions = [] if bit or altgr and vk != KeyGestures.ESC else self.machine.other_key(vk, down)
        if down and vk not in MODIFIERS and vk not in NO_LETTERS and vk not in MOUSE_VKS and not (vk == KeyGestures.ESC and actions == ["discard"] and getattr(self, "live", False)):
            self.typed_since = True
        return actions

    def handle(self, vk, down):
        done, result, actions = None, None, []
        with self.lock:
            bit = MOD_BITS.get(vk, 0)
            if bit:
                (self.mods.add if down else self.mods.discard)(vk)
            if vk in MODIFIERS:
                (self.held_mods.add if down else self.held_mods.discard)(vk)
            cap = self._capture
            if cap is not None:
                res = self._capture_event(cap, vk, down)
                if res is not None:
                    name, problem, ignore = res
                    self._capture = None
                    cap["timer"].cancel()
                    self._ignore_until_up.update(ignore)
                    done, result = cap["done"], (name, problem)
            elif vk in self._ignore_until_up:
                if not down:
                    self._ignore_until_up.discard(vk)
            else:
                actions = self._command(vk, down)
                if actions is None:
                    actions = self._handle_normal(vk, down, bit)
        if done is not None:
            self._post_mouse()
            done(*result)
            return
        for a in actions:
            self.on_action(a)

    def click(self):
        with self.lock:
            self.stop_on_release = False
            actions = self.machine.button()
        for a in actions:
            self.on_action(a)

    def reset(self):
        with self.lock:
            self.machine.clear()
            self.stop_on_release = False

    def set_key(self, vk):
        with self.lock:
            self.vk, self.machine = vk, KeyGestures()
            self.stop_on_release = False
            self._pair_active = False
        self._post_mouse()

    def set_command(self, vk):
        with self.lock:
            self.command_vk, self.command_since = vk, 0.0
        self._post_mouse()

    def set_shortcuts(self, d):
        with self.lock:
            self.shortcuts = dict(d)
            hwnd = self.hwnd
        if hwnd:
            user32.PostMessageW(hwnd, 0x8000, 0, 0)


# ---- the taskbar

APP_ID = "Lekhani.Lekhani"


class _KEY(ctypes.Structure):
    _fields_ = [("group", ctypes.c_byte * 16), ("id", w.DWORD)]


class _TEXT(ctypes.Structure):  # PROPVARIANT with a string
    _fields_ = [("kind", w.USHORT), ("_pad", w.USHORT * 3), ("text", w.LPWSTR), ("_rest", ctypes.c_void_p)]


def own_app():
    """Without this the taskbar takes Lekhani for Python and shows Python's logo. Before the first window opens."""
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def name_shortcut(path):
    """The shortcut belongs to the same app, so that pinning Lekhani to the taskbar works. Changed only if it isn't so yet. -> did it change?"""
    ole, store = ctypes.windll.ole32, ctypes.c_void_p()
    guid = lambda text: (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)
    key = _KEY(guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)
    call = lambda index, types, *args: ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(
        ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))[index])(store, *args)
    ole.CoInitializeEx(None, 2)
    ctypes.OleDLL("shell32").SHGetPropertyStoreFromParsingName(w.LPCWSTR(path), None, 2, guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), ctypes.byref(store))
    try:
        now = _TEXT()
        call(5, [ctypes.c_void_p, ctypes.c_void_p], ctypes.byref(key), ctypes.byref(now))
        same = now.kind == 31 and now.text == APP_ID
        ole.PropVariantClear(ctypes.byref(now))
        if not same:
            call(6, [ctypes.c_void_p, ctypes.c_void_p], ctypes.byref(key), ctypes.byref(_TEXT(kind=31, text=APP_ID)))
            call(7, [])
        return not same
    finally:
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))[2])(store)


def shortcuts():
    """Lekhani's own shortcuts on the Desktop and in the Start menu"""
    found, name = [], ctypes.create_unicode_buffer(260)
    for folder in (0x10, 0x02):  # Desktop, Programs
        if ctypes.windll.shell32.SHGetFolderPathW(None, folder, None, 0, name) == 0:
            path = os.path.join(name.value, "Lekhani.lnk")
            if os.path.exists(path):
                found.append(path)
    return found


def picture_shortcuts(paths, picture):
    script = ("$ErrorActionPreference='Stop'; $s=New-Object -ComObject WScript.Shell; foreach($p in ($env:BT_LINKS | ConvertFrom-Json)){"
              "$l=$s.CreateShortcut($p); $l.IconLocation=$env:BT_PICTURE+',0'; $l.Save()}")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=20, creationflags=0x08000000, check=True,
                   capture_output=True, env={**os.environ, "BT_LINKS": json.dumps(paths), "BT_PICTURE": picture})


def icons_changed():
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


# ---- typing

TERMINALS = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe", "mintty.exe", "putty.exe", "alacritty.exe", "wezterm-gui.exe"}
EDITORS = {"code.exe", "cursor.exe", "windsurf.exe", "code - insiders.exe", "pycharm64.exe", "idea64.exe", "webstorm64.exe", "devenv.exe", "sublime_text.exe", "notepad++.exe", "zed.exe"}
NO_TEXT = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def _class(hwnd):
    b = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, b, 256)
    return b.value


def target():
    """-> (window, program name, problem). problem: None, 'nowhere', 'password' or 'admin'."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd or _class(hwnd) in NO_TEXT:
        return hwnd, "", "nowhere"
    pid = w.DWORD()
    thread = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name, admin = "", False
    h = kernel32.OpenProcess(0x1000, False, pid.value)
    if h:
        b, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, b, ctypes.byref(n)):
            name = os.path.basename(b.value).lower()
        token = w.HANDLE()
        if advapi32.OpenProcessToken(h, 8, ctypes.byref(token)):
            kernel32.CloseHandle(token)
        else:
            admin = ctypes.get_last_error() == 5 and not ctypes.windll.shell32.IsUserAnAdmin()
        kernel32.CloseHandle(h)
    if admin:
        return hwnd, name, "admin"  # Windows lets no normal program type into one run as administrator
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if user32.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.hwndFocus:
        if "edit" in _class(info.hwndFocus).lower() and user32.GetWindowLongW(info.hwndFocus, -16) & 0x20:
            return hwnd, name, "password"
    return hwnd, name, None


def front():
    """-> (window in front, its process number)"""
    hwnd, pid = user32.GetForegroundWindow(), w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, pid.value


KINDS = ("email", "chat", "work", "other")
_PROGRAMS = {"email": {"outlook.exe", "olk.exe", "hxoutlook.exe", "thunderbird.exe"},
             "chat": {"whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "discord.exe", "signal.exe", "messenger.exe", "instagram.exe"},
             "work": {"slack.exe", "ms-teams.exe", "teams.exe", "winword.exe", "powerpnt.exe", "excel.exe", "onenote.exe", "notion.exe", "linear.exe"}}
_SITES = {"email": ("Gmail", "Outlook", "Yahoo Mail", "Proton Mail", "Zoho Mail"), "chat": ("WhatsApp", "Telegram", "Messenger", "Discord", "Instagram"),
          "work": ("Slack", "Microsoft Teams", "Google Docs", "Google Slides", "Google Sheets", "Notion", "LinkedIn", "Jira", "Trello", "Asana")}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe", "zen.exe"}


def kind_of(program, title, own=None):
    """email, chat, work or other. own: {program: kind} chosen by the user. Websites are known by a part of the window's title,
    such as "Inbox (2) - me@x.com - Gmail - Google Chrome"; a page about WhatsApp is not WhatsApp."""
    if own and program in own:
        return own[program]
    for kind, names in _PROGRAMS.items():
        if program in names:
            return kind
    if program in BROWSERS:
        for part in re.split(r"\s[-–—|•·]\s", title)[::-1]:
            part = re.sub(r"^\(\d+\+?\)\s*|\s+and \d+ more pages?$", "", part.strip().strip("\u200e\u200b"))
            for kind, names in _SITES.items():
                if any(re.fullmatch(re.escape(n) + r"(?: Web| Business| \(\d+\))?", part) for n in names):
                    return kind
    return "other"


def title_of(hwnd):
    b = ctypes.create_unicode_buffer(400)
    user32.GetWindowTextW(hwnd, b, 400)
    return b.value


def _key(vk=0, scan=0, flags=0):
    return INPUT(1, _U(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def hands_off(seconds=1.5):
    """Waits until Ctrl, Alt, Shift and Win are let go; with them held, letters would become shortcuts."""
    end = time.time() + seconds
    while any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in MODIFIERS):
        if time.time() > end:
            return False
        time.sleep(0.01)
    return True


def copy_selection():
    """Presses Ctrl+C in the app in front. -> whether something was copied"""
    before = user32.GetClipboardSequenceNumber()
    if not hands_off():
        return False
    keys = [_key(0x11), _key(0x43), _key(0x43, 0, 2), _key(0x11, 0, 2)]
    user32.SendInput(4, (INPUT * 4)(*keys), ctypes.sizeof(INPUT))
    end = time.time() + 0.8
    while time.time() < end:
        if user32.GetClipboardSequenceNumber() != before:
            time.sleep(0.08)  # some apps write several formats
            return True
        time.sleep(0.02)
    return False


last_click = (0.0, 0, 0)  # when and where, as clicked() saw it


def has_caret():
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    return bool(user32.GetGUIThreadInfo(user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None), ctypes.byref(info)) and info.hwndCaret)


def like_a_browser(window):
    return _class(window) in ("Chrome_WidgetWin_1", "MozillaWindowClass")


def buttons_down():
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (1, 2, 4))


def clicked(but=None):
    """Was a mouse button pressed since the last call? Not on Lekhani's own pill or window: that leaves the caret alone."""
    if not any([user32.GetAsyncKeyState(vk) & 0x8001 for vk in (1, 2, 4) if vk != but]):
        return False
    global last_click
    at, pid = w.POINT(), w.DWORD()
    user32.GetCursorPos(ctypes.byref(at))
    user32.GetWindowThreadProcessId(user32.WindowFromPoint(at), ctypes.byref(pid))
    if pid.value == os.getpid():
        return False
    last_click = time.monotonic(), at.x, at.y
    return True


def held_modifiers():
    return [vk for vk in MODIFIERS if user32.GetAsyncKeyState(vk) & 0x8000]


def type_text(text, program="", window=None):
    """Types the characters themselves, so any script works with any keyboard layout and the clipboard is left alone."""
    if program in TERMINALS:
        text = " ".join(text.split())  # a line break could run a command
    if not hands_off() or window is not None and user32.GetForegroundWindow() != window:
        return False
    events = _letters(text)
    for i in range(0, len(events), 20):
        if not _send([e for group in events[i:i + 20] for e in group]):
            return False
        time.sleep(0.008)  # slow apps lose letters otherwise
    return True


def _letters(text):
    events = []
    for ch in text:
        if ch == "\n":  # Shift+Enter: a new line in chats too, instead of sending the message
            events.append([_key(0x10), _key(0x0D), _key(0x0D, 0, 2), _key(0x10, 0, 2)])
            continue
        units = ch.encode("utf-16-le")
        events.append([_key(0, int.from_bytes(units[i:i + 2], "little"), 4 | up) for up in (0, 2) for i in range(0, len(units), 2)])
    return events


def _send(events):
    return user32.SendInput(len(events), (INPUT * len(events))(*events), ctypes.sizeof(INPUT)) == len(events)


def type_live(text, backspaces, window):
    """A few letters or backspaces. None: not now, because Ctrl, Alt, Shift or Win is held. Letters get lost then and Backspace deletes
    whole words; letting the key go for the user doesn't help, as the keyboard presses it again 30 times a second."""
    if held_modifiers():
        return None
    if user32.GetForegroundWindow() != window or not _send([e for g in [[_key(8), _key(8, 0, 2)]] * backspaces + _letters(text) for e in g]):
        return False
    time.sleep(0.008)
    return True


def press_enter(window, guard=None):
    """Only if the window the text went to is still in front."""
    time.sleep(0.15)  # the app takes in the last letters first
    if user32.GetForegroundWindow() != window or not hands_off():
        return False
    if guard is not None and (not guard() or held_modifiers()):
        return False
    return user32.SendInput(2, (INPUT * 2)(_key(0x0D), _key(0x0D, 0, 2)), ctypes.sizeof(INPUT)) == 2


def never_take_focus(hwnd):
    user32.SetWindowLongPtrW(hwnd, -20, user32.GetWindowLongPtrW(hwnd, -20) | 0x08000000 | 0x80)


# ---- start with Windows, one copy at a time

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def starts_with_windows():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
            for name in ("Lekhani", "BolType"):
                entry = _entry(k, name)
                if entry and _same_command(entry[0]):
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED) as approved:
                            status = _entry(approved, name)
                    except FileNotFoundError:
                        return True
                    return not status or not isinstance(status[0], bytes) or not status[0] or status[0][0] % 2 == 0
    except OSError:
        pass
    return False


def _command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --hidden'
    return f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}" --hidden'


def _same_path(left, right):
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def _same_command(command):
    parts = re.fullmatch(r'"([^"]+)"\s+"([^"]+)"\s+--hidden', command, re.I) if isinstance(command, str) else None
    if getattr(sys, "frozen", False) or not parts:
        return command == _command()
    exe, script = parts.groups()
    other_python = {"python.exe": "pythonw.exe", "pythonw.exe": "python.exe"}.get(os.path.basename(sys.executable).lower())
    return _same_path(script, sys.argv[0]) and (_same_path(exe, sys.executable) or
            bool(other_python and _same_path(exe, os.path.join(os.path.dirname(sys.executable), other_python))))


def _entry(key, name):
    try:
        return winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None


def migrate_autostart():
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, access)
    except FileNotFoundError:
        return False
    with key as k:
        old, new = _entry(k, "BolType"), _entry(k, "Lekhani")
        if not old or not _same_command(old[0]):
            return bool(new)
        if new and not _same_command(new[0]):
            raise FileExistsError("The Lekhani startup entry points to a different program")
        if not new:
            try:
                approved = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED, 0, access)
            except FileNotFoundError:
                pass
            else:
                with approved as state:
                    status = _entry(state, "BolType")
                    if status:
                        winreg.SetValueEx(state, "Lekhani", 0, status[1], status[0])
                    elif _entry(state, "Lekhani"):
                        winreg.DeleteValue(state, "Lekhani")
        winreg.DeleteValue(k, "BolType")
        if not new:
            try:
                winreg.SetValueEx(k, "Lekhani", 0, old[1], old[0])
            except OSError:
                winreg.SetValueEx(k, "BolType", 0, old[1], old[0])
                raise
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED, 0, access) as state:
                if _entry(state, "BolType"):
                    winreg.DeleteValue(state, "BolType")
        except FileNotFoundError:
            pass
        return True


def start_with_windows(on):
    migrate_autostart()
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    open_key = winreg.CreateKeyEx if on else winreg.OpenKey
    with open_key(winreg.HKEY_CURRENT_USER, _RUN, 0, access) as k:
        entry = _entry(k, "Lekhani")
        if on:
            if entry and not _same_command(entry[0]):
                raise FileExistsError("The Lekhani startup entry points to a different program")
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED, 0, access) as approved:
                    if _entry(approved, "Lekhani"):
                        winreg.DeleteValue(approved, "Lekhani")
            except FileNotFoundError:
                pass
            winreg.SetValueEx(k, "Lekhani", 0, winreg.REG_SZ, _command())
        elif entry and _same_command(entry[0]):
            winreg.DeleteValue(k, "Lekhani")


def _shortcut_info(shell_folder):
    script = (
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$d=[Environment]::GetFolderPath($env:BT_LINK_FOLDER); if(!$d){exit};"
        "$s=New-Object -ComObject WScript.Shell; $r=@{folder=$d};"
        "foreach($n in 'BolType','Lekhani'){"
        "$p=Join-Path $d ($n+'.lnk'); if(Test-Path -LiteralPath $p){"
        "$l=$s.CreateShortcut($p); $r[$n]=@($l.TargetPath,$l.Arguments,$l.WorkingDirectory)}};"
        "$r | ConvertTo-Json -Compress"
    )
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         env={**os.environ, "BT_LINK_FOLDER": shell_folder}, capture_output=True,
                         encoding="utf-8-sig", timeout=10, creationflags=0x08000000, check=True)
    return json.loads(out.stdout) if out.stdout.strip() else {}


def migrate_shortcut(shell_folder):
    info = _shortcut_info(shell_folder)

    def ours(link):
        if not link:
            return False
        exe, args, cwd = link
        if getattr(sys, "frozen", False):
            return _same_path(exe, sys.executable)
        script = os.path.join(cwd, args.strip().strip('"'))
        return os.path.basename(exe).lower() in ("python.exe", "pythonw.exe") and _same_path(script, sys.argv[0])

    if not ours(info.get("BolType")):
        return
    old = os.path.join(info["folder"], "BolType.lnk")
    new = os.path.join(info["folder"], "Lekhani.lnk")
    if "Lekhani" not in info:
        os.rename(old, new)
    elif ours(info["Lekhani"]):
        os.remove(old)
    else:
        raise FileExistsError("The Lekhani shortcut points to a different program")


VERSION = "78"  # raise with every update: a newer copy gets no answer from an older one, and so replaces it
_NAME = "Local\\" + os.environ.get("BOLTYPE_NAME", "BolType")  # tests use their own name
kernel32.CreateEventW.argtypes, kernel32.CreateEventW.restype = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR], w.HANDLE
kernel32.SetEvent.argtypes = [w.HANDLE]
kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]


kernel32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]


def only_copy():
    """True if this copy should run. If BolType already runs, that copy is asked to show its window and this one ends.
    If it doesn't answer (stuck, or an older version), it is closed and this copy takes over, so a click always opens BolType."""
    global _mutex, _event, _answer
    _event = kernel32.CreateEventW(None, False, False, _NAME + "Show" + VERSION)
    _answer = kernel32.CreateEventW(None, False, False, _NAME + "Shown" + VERSION)
    _mutex = kernel32.CreateMutexW(None, False, _NAME)
    if ctypes.get_last_error() != 183:
        return True
    if "--update" in sys.argv:  # started by the running copy itself, which waits for this
        _close_stuck_copy()
        return True
    if "--hidden" in sys.argv:
        return False
    user32.AllowSetForegroundWindow(w.DWORD(-1))
    kernel32.SetEvent(_event)
    if kernel32.WaitForSingleObject(_answer, 4000) == 0:
        return False
    kernel32.WaitForSingleObject(_event, 0)  # nobody took it
    _close_stuck_copy()
    return True


def other_copies():
    """Process numbers of other running BolTypes. Its windows can't be used for this: a closed settings window is gone."""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' or Name='python.exe'\" | Where-Object { $_.CommandLine -match 'BolType\\.py' }"
              " | ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    test = os.environ.get("BOLTYPE_NAME")  # tests must never touch the real one
    rows = [line.split("|", 1) for line in out.splitlines() if "|" in line]
    return {int(pid) for pid, line in rows if (f"--name={test}" in line if test else "--name=" not in line)} - {os.getpid(), os.getppid()}


def _close_stuck_copy():
    for pid in other_copies():
        h = kernel32.OpenProcess(0x1 | 0x100000, False, pid)
        if h:
            kernel32.TerminateProcess(h, 0)
            kernel32.WaitForSingleObject(h, 3000)
            kernel32.CloseHandle(h)


def newer_installed():
    """Has another version been installed since this copy started? Only once its files have been there for half a minute."""
    try:
        path = os.path.abspath(__file__)
        folder = os.path.dirname(path)
        if time.time() - max(os.path.getmtime(os.path.join(folder, f)) for f in os.listdir(folder) if f.endswith(".py")) < 30:
            return False
        with open(path, encoding="utf-8") as f:
            found = re.search(r'^VERSION = "(\d+)"', f.read(), re.M)
        return bool(found) and int(found[1]) > int(VERSION)
    except OSError:
        return False


def start_newer(show=False):
    """The new version closes this copy as soon as it runs."""
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "BolType.py")
    names = [a for a in sys.argv[1:] if a.startswith("--name=")]
    subprocess.Popen([sys.executable, script, *([] if show else ["--hidden"]), "--update", *names], cwd=os.path.dirname(script), close_fds=True)


def when_opened_again(call):
    def wait():
        while kernel32.WaitForSingleObject(_event, 0xFFFFFFFF) == 0:
            call()
    threading.Thread(target=wait, daemon=True, name="opened again").start()


def answer():
    kernel32.SetEvent(_answer)
