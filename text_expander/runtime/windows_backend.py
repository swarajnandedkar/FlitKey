from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
from ctypes import wintypes

from ..models import CapabilityReport, Snippet, normalize_hotkey
from ..placeholders import collect_fields, render_placeholders
from .base import RuntimeBackend


ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", ctypes.c_ssize_t),
        ("time", wintypes.DWORD),
        ("pt", POINT),
        ("lPrivate", wintypes.DWORD),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", wintypes.DWORD), ("data", INPUTUNION)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class WindowsBackend(RuntimeBackend):
    """Native Windows keyboard hook and Unicode text injection backend."""

    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    WM_KEYUP = 0x0101
    WM_SYSKEYDOWN = 0x0104
    WM_SYSKEYUP = 0x0105
    WM_QUIT = 0x0012
    PM_NOREMOVE = 0x0000

    LLKHF_INJECTED = 0x0010
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    TO_UNICODE_NO_STATE_CHANGE = 0x0004
    SMTO_ABORTIFHUNG = 0x0002
    WM_GETTEXT = 0x000D
    EM_GETPASSWORDCHAR = 0x00D2
    SEND_MESSAGE_TIMEOUT_MS = 25
    SENSITIVE_CONTEXT_TTL = 0.25
    CF_UNICODETEXT = 13

    VK_BACK = 0x08
    VK_TAB = 0x09
    VK_RETURN = 0x0D
    VK_SHIFT = 0x10
    VK_CONTROL = 0x11
    VK_MENU = 0x12
    VK_ESCAPE = 0x1B
    VK_SPACE = 0x20
    VK_PRIOR = 0x21
    VK_NEXT = 0x22
    VK_END = 0x23
    VK_HOME = 0x24
    VK_LEFT = 0x25
    VK_UP = 0x26
    VK_RIGHT = 0x27
    VK_DOWN = 0x28
    VK_INSERT = 0x2D
    VK_DELETE = 0x2E
    VK_LWIN = 0x5B
    VK_RWIN = 0x5C
    VK_F1 = 0x70
    VK_F24 = 0x87
    VK_LSHIFT = 0xA0
    VK_RSHIFT = 0xA1
    VK_LCONTROL = 0xA2
    VK_RCONTROL = 0xA3
    VK_LMENU = 0xA4
    VK_RMENU = 0xA5
    VK_OEM_1 = 0xBA
    VK_OEM_PLUS = 0xBB
    VK_OEM_COMMA = 0xBC
    VK_OEM_MINUS = 0xBD
    VK_OEM_PERIOD = 0xBE
    VK_OEM_2 = 0xBF
    VK_OEM_3 = 0xC0
    VK_OEM_4 = 0xDB
    VK_OEM_5 = 0xDC
    VK_OEM_6 = 0xDD
    VK_OEM_7 = 0xDE

    _SHIFT_VKS = frozenset({VK_SHIFT, VK_LSHIFT, VK_RSHIFT})
    _CTRL_VKS = frozenset({VK_CONTROL, VK_LCONTROL, VK_RCONTROL})
    _ALT_VKS = frozenset({VK_MENU, VK_LMENU, VK_RMENU})
    _WIN_VKS = frozenset({VK_LWIN, VK_RWIN})
    _MODIFIER_VKS = _SHIFT_VKS | _CTRL_VKS | _ALT_VKS | _WIN_VKS
    _RELEASE_MODIFIER_VKS = (
        VK_LCONTROL,
        VK_RCONTROL,
        VK_LMENU,
        VK_RMENU,
        VK_LSHIFT,
        VK_RSHIFT,
        VK_LWIN,
        VK_RWIN,
    )
    _BUFFER_RESET_VKS = frozenset(
        {
            VK_TAB,
            VK_RETURN,
            VK_ESCAPE,
            VK_PRIOR,
            VK_NEXT,
            VK_END,
            VK_HOME,
            VK_LEFT,
            VK_UP,
            VK_RIGHT,
            VK_DOWN,
            VK_DELETE,
        }
    )
    _SPECIAL_HOTKEY_NAMES = {
        VK_SPACE: "Space",
        VK_RETURN: "Enter",
        VK_TAB: "Tab",
        VK_ESCAPE: "Escape",
        VK_BACK: "Backspace",
        VK_INSERT: "Insert",
        VK_DELETE: "Delete",
        VK_HOME: "Home",
        VK_END: "End",
        VK_PRIOR: "PageUp",
        VK_NEXT: "PageDown",
        VK_LEFT: "Left",
        VK_UP: "Up",
        VK_RIGHT: "Right",
        VK_DOWN: "Down",
        VK_OEM_1: ";",
        VK_OEM_PLUS: "=",
        VK_OEM_COMMA: ",",
        VK_OEM_MINUS: "-",
        VK_OEM_PERIOD: ".",
        VK_OEM_2: "/",
        VK_OEM_3: "`",
        VK_OEM_4: "[",
        VK_OEM_5: "\\",
        VK_OEM_6: "]",
        VK_OEM_7: "'",
    }

    def __init__(self) -> None:
        supported = sys.platform == "win32"
        report = CapabilityReport(
            session_type="windows",
            backend_name="windows-native",
            typed_expansion_supported=supported,
            global_hotkeys_supported=supported,
            tray_supported=True,
            autostart_supported=supported,
            status_message=(
                "Windows backend ready."
                if supported
                else "The Windows backend is only available on Windows."
            ),
        )
        super().__init__(report)

        self._snippets: list[Snippet] = []
        self._case_sensitive = False
        self._buffer = ""
        self._pre_lctrl_buffer = ""
        self._lctrl_down_time = 0
        self._pressed_vks: set[int] = set()
        self._last_fg_hwnd = 0
        self._running = False
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook_handle: int | None = None
        self._hook_proc = None
        # Cached foreground keyboard layout (see _current_layout).
        self._layout_hwnd: int | None = None
        self._layout: int = 0
        self._layout_checked_at: float = 0.0
        self._active_win_cache: tuple[int, str, float] = (0, "", 0.0)
        self._sensitive_ctx_cache: tuple[int, int, bool, float] = (0, 0, False, 0.0)
        self._injection_queue: queue.Queue = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._message_queue_ready = threading.Event()
        self._api_ready = False
        self._user32 = None
        self._kernel32 = None
        self._hook_proc_type = None

        if supported:
            try:
                self._configure_win32_api()
                self._api_ready = True
            except (AttributeError, OSError) as error:
                self._set_capability_failure(f"Windows input API unavailable: {error}")

    def _configure_win32_api(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._hook_proc_type = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            ctypes.c_int,
            wintypes.WPARAM,
            ctypes.c_ssize_t,
        )

        self._user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            self._hook_proc_type,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        self._user32.SetWindowsHookExW.restype = ctypes.c_void_p
        self._user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        self._user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        self._user32.CallNextHookEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            wintypes.WPARAM,
            ctypes.c_ssize_t,
        ]
        self._user32.CallNextHookEx.restype = ctypes.c_ssize_t
        self._user32.GetMessageW.argtypes = [
            ctypes.POINTER(MSG),
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.UINT,
        ]
        self._user32.GetMessageW.restype = ctypes.c_int
        self._user32.PeekMessageW.argtypes = [
            ctypes.POINTER(MSG),
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        ]
        self._user32.PeekMessageW.restype = wintypes.BOOL
        self._user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        self._user32.TranslateMessage.restype = wintypes.BOOL
        self._user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        self._user32.DispatchMessageW.restype = ctypes.c_ssize_t
        self._user32.PostThreadMessageW.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            ctypes.c_ssize_t,
        ]
        self._user32.PostThreadMessageW.restype = wintypes.BOOL
        self._user32.GetKeyboardState.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        self._user32.GetKeyboardState.restype = wintypes.BOOL
        self._user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
        self._user32.GetKeyboardLayout.restype = ctypes.c_void_p
        self._user32.ToUnicodeEx.argtypes = [
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.c_wchar_p,
            ctypes.c_int,
            wintypes.UINT,
            ctypes.c_void_p,
        ]
        self._user32.ToUnicodeEx.restype = ctypes.c_int
        self._user32.GetForegroundWindow.argtypes = []
        self._user32.GetForegroundWindow.restype = wintypes.HWND
        self._user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user32.GetAsyncKeyState.restype = wintypes.SHORT
        self._user32.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
        self._user32.GetWindowTextW.restype = ctypes.c_int
        self._user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
        self._user32.GetGUIThreadInfo.restype = wintypes.BOOL
        self._user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._user32.SendMessageW.restype = ctypes.c_ssize_t
        self._user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ULONG_PTR),
        ]
        self._user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        self._user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.GetWindowLongW.restype = ctypes.c_long
        self._user32.GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
        self._user32.GetClassNameW.restype = ctypes.c_int
        self._user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._user32.OpenInputDesktop.restype = ctypes.c_void_p
        self._user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        self._user32.CloseDesktop.restype = wintypes.BOOL
        self._user32.OpenClipboard.argtypes = [wintypes.HWND]
        self._user32.OpenClipboard.restype = wintypes.BOOL
        self._user32.CloseClipboard.argtypes = []
        self._user32.CloseClipboard.restype = wintypes.BOOL
        self._user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        self._user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        self._user32.GetClipboardData.argtypes = [wintypes.UINT]
        self._user32.GetClipboardData.restype = wintypes.HANDLE
        self._user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(INPUT),
            ctypes.c_int,
        ]
        self._user32.SendInput.restype = wintypes.UINT

        self._kernel32.GetCurrentThreadId.argtypes = []
        self._kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        self._kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        self._kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL
        self._kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        self._kernel32.GlobalLock.restype = ctypes.c_void_p
        self._kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        self._kernel32.GlobalUnlock.restype = wintypes.BOOL
        self._kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_wchar_p,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    def start(self, snippets: list[Snippet], case_sensitive: bool) -> None:
        with self._state_lock:
            self._snippets = list(snippets)
            self._case_sensitive = case_sensitive
            self._buffer = ""
        if not self._api_ready:
            self.status_changed.emit(self.capability_report.status_message)
            return
        with self._state_lock:
            if self._running:
                return
            self._running = True
        self._message_queue_ready.clear()
        self._worker_thread = threading.Thread(
            target=self._run_injection_worker,
            name="FlitKeyWindowsInjector",
            daemon=True,
        )
        self._worker_thread.start()
        self._thread = threading.Thread(
            target=self._run_message_loop,
            name="FlitKeyWindowsHook",
            daemon=True,
        )
        self._thread.start()

    def reload(self, snippets: list[Snippet], case_sensitive: bool) -> None:
        if self._is_running():
            with self._state_lock:
                self._snippets = list(snippets)
                self._case_sensitive = case_sensitive
            return
        self.stop()
        self.start(snippets, case_sensitive)

    def stop(self) -> None:
        with self._state_lock:
            self._running = False
        if self._thread is not None:
            self._message_queue_ready.wait(timeout=0.5)
        thread_id = self._thread_id
        if thread_id and self._user32 is not None:
            self._user32.PostThreadMessageW(thread_id, self.WM_QUIT, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._thread = None
        while True:
            try:
                self._injection_queue.get_nowait()
            except queue.Empty:
                break
        if self._worker_thread:
            self._injection_queue.put(None)
            if self._worker_thread is not threading.current_thread():
                self._worker_thread.join(timeout=1.0)
            self._worker_thread = None
        with self._state_lock:
            self._pressed_vks.clear()
            self._buffer = ""
            self._pre_lctrl_buffer = ""
            self._last_fg_hwnd = 0
            self._sensitive_ctx_cache = (0, 0, False, 0.0)

    def can_inject_text(self) -> bool:
        return self._api_ready

    def _get_clipboard_text(self) -> str:
        """Read CF_UNICODETEXT directly via Win32 so worker threads never touch Qt clipboard."""
        if self._user32 is None or self._kernel32 is None:
            return ""
        opened = False
        for _ in range(3):
            if self._user32.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.005)
        if not opened:
            return ""
        try:
            if not self._user32.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
                return ""
            handle = self._user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = self._kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self._kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            self._user32.CloseClipboard()

    def inject_text(
        self, text: str, preserve_trailing_newline: bool = True, values: dict[str, str] | None = None
    ) -> bool:
        if not self.can_inject_text():
            return False

        if "{{clipboard}}" in text and threading.current_thread() is not threading.main_thread():
            clip = self._get_clipboard_text()
            try:
                rendered = render_placeholders(text, values, clipboard_text=clip)
            except TypeError:
                rendered = render_placeholders(text.replace("{{clipboard}}", clip), values)
        else:
            rendered = render_placeholders(text, values)
        if not preserve_trailing_newline:
            rendered = self._strip_single_trailing_newline(rendered)

        cursor_index = rendered.find("{{cursor}}")
        if cursor_index != -1:
            before_cursor = rendered[:cursor_index]
            after_cursor = rendered[cursor_index + len("{{cursor}}") :].replace("{{cursor}}", "")
            typed_text = before_cursor + after_cursor
            move_left = len(after_cursor.replace("\r\n", "\n").replace("\r", "\n"))
        else:
            typed_text = rendered
            move_left = 0

        if not self._send_text(typed_text):
            return False
        if move_left and not self._send_virtual_key(self.VK_LEFT, move_left):
            return False
        return True

    @staticmethod
    def _strip_single_trailing_newline(text: str) -> str:
        if text.endswith("\r\n"):
            return text[:-2]
        if text.endswith(("\n", "\r")):
            return text[:-1]
        return text

    def _release_held_modifiers(self) -> None:
        with self._state_lock:
            held = set(self._pressed_vks)
        inputs = [
            self._keyboard_input(vk, 0, self.KEYEVENTF_KEYUP)
            for vk in self._RELEASE_MODIFIER_VKS
            if vk in held
        ]
        if inputs:
            self._send_inputs(inputs)

    def _run_injection_worker(self) -> None:
        while self._is_running():
            try:
                task = self._injection_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if task is None:
                break
            try:
                action, payload = task
                if action == "keyword":
                    snippet, prior_count, visible_prefix = payload
                    if prior_count and not self._send_virtual_key(self.VK_BACK, prior_count):
                        continue
                    if collect_fields(snippet.expansion_text):
                        self.fill_requested.emit(snippet.id, False)
                        continue
                    if self.inject_text(snippet.expansion_text, preserve_trailing_newline=False):
                        self.snippet_triggered.emit(snippet.id)
                    elif visible_prefix:
                        self._send_text(visible_prefix)
                elif action == "hotkey":
                    snippet = payload
                    if collect_fields(snippet.expansion_text):
                        self.fill_requested.emit(snippet.id, True)
                        continue
                    self._release_held_modifiers()
                    if self.inject_text(snippet.expansion_text):
                        self.snippet_triggered.emit(snippet.id)
            except Exception:
                pass

    def _run_message_loop(self) -> None:
        assert self._user32 is not None
        assert self._kernel32 is not None
        assert self._hook_proc_type is not None

        message = MSG()
        with self._state_lock:
            self._thread_id = int(self._kernel32.GetCurrentThreadId())
        self._user32.PeekMessageW(
            ctypes.byref(message),
            None,
            0,
            0,
            self.PM_NOREMOVE,
        )
        self._message_queue_ready.set()

        self._hook_proc = self._hook_proc_type(self._keyboard_proc)
        module_handle = self._kernel32.GetModuleHandleW(None)
        self._hook_handle = self._user32.SetWindowsHookExW(
            self.WH_KEYBOARD_LL,
            self._hook_proc,
            module_handle,
            0,
        )
        if not self._hook_handle:
            error_code = ctypes.get_last_error()
            with self._state_lock:
                self._running = False
                self._thread_id = 0
            self._set_capability_failure(
                f"Could not start the Windows keyboard hook (error {error_code})."
            )
            return

        self.status_changed.emit("Windows backend ready.")
        try:
            while self._is_running():
                result = self._user32.GetMessageW(
                    ctypes.byref(message),
                    None,
                    0,
                    0,
                )
                if result <= 0:
                    break
                self._user32.TranslateMessage(ctypes.byref(message))
                self._user32.DispatchMessageW(ctypes.byref(message))
        finally:
            if self._hook_handle:
                self._user32.UnhookWindowsHookEx(self._hook_handle)
            self._hook_handle = None
            self._hook_proc = None
            with self._state_lock:
                self._thread_id = 0
                self._running = False

    def _is_running(self) -> bool:
        with self._state_lock:
            return self._running

    def _keyboard_proc(self, code: int, message: int, event_pointer: int) -> int:
        if code < 0:
            return self._call_next_hook(code, message, event_pointer)

        try:
            event = ctypes.cast(
                event_pointer,
                ctypes.POINTER(KBDLLHOOKSTRUCT),
            ).contents
            if event.flags & self.LLKHF_INJECTED:
                return self._call_next_hook(code, message, event_pointer)

            if message in {self.WM_KEYDOWN, self.WM_SYSKEYDOWN}:
                if self._handle_key_down(event):
                    return 1
            elif message in {self.WM_KEYUP, self.WM_SYSKEYUP}:
                with self._state_lock:
                    vk = int(event.vkCode)
                    self._pressed_vks.discard(vk)
                    if vk == self.VK_LCONTROL:
                        self._pre_lctrl_buffer = ""
                    if vk in self._MODIFIER_VKS:
                        self._layout_checked_at = 0.0
        except Exception:
            # Native callbacks must never unwind through the Windows hook API.
            with self._state_lock:
                self._buffer = ""
                self._pre_lctrl_buffer = ""

        return self._call_next_hook(code, message, event_pointer)

    def _call_next_hook(self, code: int, message: int, event_pointer: int) -> int:
        if self._user32 is None:
            return 0
        return int(
            self._user32.CallNextHookEx(
                self._hook_handle,
                code,
                message,
                event_pointer,
            )
        )

    def _get_window_text(self, hwnd: int, max_chars: int = 512) -> str:
        if self._user32 is None or not hwnd:
            return ""
        title_buf = ctypes.create_unicode_buffer(max_chars)
        if hasattr(self._user32, "SendMessageTimeoutW"):
            result = ULONG_PTR()
            ok = self._user32.SendMessageTimeoutW(
                hwnd,
                self.WM_GETTEXT,
                max_chars,
                ctypes.addressof(title_buf),
                self.SMTO_ABORTIFHUNG,
                self.SEND_MESSAGE_TIMEOUT_MS,
                ctypes.byref(result),
            )
            if ok:
                return title_buf.value
            return ""
        if hasattr(self._user32, "GetWindowTextW") and self._user32.GetWindowTextW(
            hwnd, title_buf, max_chars
        ):
            return title_buf.value
        return ""

    def _get_password_char(self, hwnd_focus: int) -> int:
        if self._user32 is None or not hwnd_focus:
            return 0
        if hasattr(self._user32, "SendMessageTimeoutW"):
            result = ULONG_PTR()
            ok = self._user32.SendMessageTimeoutW(
                hwnd_focus,
                self.EM_GETPASSWORDCHAR,
                0,
                0,
                self.SMTO_ABORTIFHUNG,
                self.SEND_MESSAGE_TIMEOUT_MS,
                ctypes.byref(result),
            )
            return int(result.value) if ok else 0
        if hasattr(self._user32, "SendMessageW"):
            pw_char = self._user32.SendMessageW(hwnd_focus, self.EM_GETPASSWORDCHAR, 0, 0)
            if isinstance(pw_char, int) and not isinstance(pw_char, bool):
                return pw_char
        return 0

    def _active_window_name(self) -> str:
        if self._user32 is None:
            return ""
        try:
            hwnd = self._user32.GetForegroundWindow()
            if not hwnd:
                return ""
            now = time.time()
            with self._state_lock:
                cached_hwnd, cached_name, cached_ts = self._active_win_cache
                if cached_hwnd == hwnd and now - cached_ts < 1.0:
                    return cached_name

            name = ""
            pid = wintypes.DWORD()
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value and self._kernel32 is not None:
                # 0x1000 = PROCESS_QUERY_LIMITED_INFORMATION
                h_proc = self._kernel32.OpenProcess(0x1000, False, pid.value)
                if h_proc:
                    try:
                        buf_size = wintypes.DWORD(1024)
                        buf = ctypes.create_unicode_buffer(1024)
                        if self._kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_size)):
                            name = buf.value.rsplit("\\", 1)[-1]
                    finally:
                        self._kernel32.CloseHandle(h_proc)

            if not name:
                name = self._get_window_text(hwnd, 512)

            with self._state_lock:
                self._active_win_cache = (hwnd, name, now)
            return name
        except Exception:
            return ""

    def _reconcile_modifiers(self, *, clear_on_untracked: bool = False) -> None:
        with self._state_lock:
            held_modifiers = self._pressed_vks & self._MODIFIER_VKS
            if not held_modifiers:
                return
            if (
                self._user32 is not None
                and hasattr(self._user32, "GetAsyncKeyState")
                and (self._api_ready or not clear_on_untracked)
            ):
                for vk in list(held_modifiers):
                    state = self._user32.GetAsyncKeyState(vk)
                    if isinstance(state, int) and not isinstance(state, bool):
                        if (state & 0x8000) == 0:
                            self._pressed_vks.discard(vk)
                    elif clear_on_untracked:
                        self._pressed_vks.discard(vk)
            elif clear_on_untracked:
                for vk in list(held_modifiers):
                    self._pressed_vks.discard(vk)

    def _sync_foreground_window(self) -> None:
        if self._user32 is None or not hasattr(self._user32, "GetForegroundWindow"):
            return
        try:
            hwnd = int(self._user32.GetForegroundWindow() or 0)
        except (TypeError, ValueError):
            return
        with self._state_lock:
            if self._last_fg_hwnd and hwnd != self._last_fg_hwnd:
                self._reconcile_modifiers(clear_on_untracked=True)
            self._last_fg_hwnd = hwnd

    def _is_pause_hotkey_match(self, vk_code: int) -> bool:
        key_name = self._hotkey_name_for_vk(vk_code)
        if not key_name:
            return False

        if self._api_ready and self._running:
            self._reconcile_modifiers()
        with self._state_lock:
            modifiers: list[str] = []
            if self._pressed_vks & self._CTRL_VKS:
                modifiers.append("Ctrl")
            if self._pressed_vks & self._ALT_VKS:
                modifiers.append("Alt")
            if self._pressed_vks & self._SHIFT_VKS:
                modifiers.append("Shift")
            if self._pressed_vks & self._WIN_VKS:
                modifiers.append("Win")
            pause_hotkey = self._pause_hotkey

        pressed = "+".join(modifiers + [key_name])
        return normalize_hotkey(pressed) == normalize_hotkey(pause_hotkey)

    def _inspect_sensitive_window(self, hwnd_fg: int, hwnd_focus: int) -> bool:
        assert self._user32 is not None
        if hwnd_focus:
            if self._get_password_char(hwnd_focus) != 0:
                return True

            # GWL_STYLE = -16, ES_PASSWORD = 0x0020
            if hasattr(self._user32, "GetWindowLongW"):
                style = self._user32.GetWindowLongW(hwnd_focus, -16)
                if isinstance(style, int) and not isinstance(style, bool) and (style & 0x0020):
                    return True

            # Check control class name
            if hasattr(self._user32, "GetClassNameW"):
                cls_buf = ctypes.create_unicode_buffer(128)
                if self._user32.GetClassNameW(hwnd_focus, cls_buf, 128):
                    cls_lower = cls_buf.value.lower()
                    if any(k in cls_lower for k in ("password", "credential", "pinbox", "secret")):
                        return True

        title = self._get_window_text(hwnd_fg, 512)
        if title:
            title_lower = title.lower()
            if any(
                k in title_lower
                for k in (
                    "credential",
                    "windows security",
                    "user account control",
                    "pinentry",
                    "keepass",
                    "bitwarden",
                    "1password",
                )
            ):
                return True

        return False

    def _is_sensitive_context(self) -> bool:
        if self._user32 is None:
            return False
        try:
            # 1. Check if Secure Desktop is active (UAC elevation prompt, Windows lock/logon)
            if hasattr(self._user32, "OpenInputDesktop"):
                h_desk = self._user32.OpenInputDesktop(0, False, 0x0100)
                if not h_desk:
                    # ERROR_ACCESS_DENIED (5) indicates active secure desktop
                    if ctypes.get_last_error() == 5:
                        with self._state_lock:
                            self._pressed_vks.clear()
                            self._pre_lctrl_buffer = ""
                        return True
                elif hasattr(self._user32, "CloseDesktop"):
                    self._user32.CloseDesktop(h_desk)

            # 2. Check focused window control & title (cached per (hwnd_fg, hwnd_focus))
            hwnd_fg = self._user32.GetForegroundWindow()
            if not hwnd_fg:
                return False

            hwnd_focus = 0
            tid = self._user32.GetWindowThreadProcessId(hwnd_fg, None)
            if isinstance(tid, int) and not isinstance(tid, bool) and tid and hasattr(self._user32, "GetGUIThreadInfo"):
                gui_info = GUITHREADINFO()
                gui_info.cbSize = ctypes.sizeof(GUITHREADINFO)
                if self._user32.GetGUIThreadInfo(tid, ctypes.byref(gui_info)):
                    hwnd_focus = int(gui_info.hwndFocus or 0)

            now = time.time()
            with self._state_lock:
                cached_fg, cached_focus, cached_result, cached_ts = self._sensitive_ctx_cache
                if (
                    cached_fg == hwnd_fg
                    and cached_focus == hwnd_focus
                    and (now - cached_ts) < self.SENSITIVE_CONTEXT_TTL
                ):
                    return cached_result

            sensitive = self._inspect_sensitive_window(hwnd_fg, hwnd_focus)
            with self._state_lock:
                self._sensitive_ctx_cache = (hwnd_fg, hwnd_focus, sensitive, now)
            return sensitive
        except Exception:
            return False

    def _handle_key_down(self, event: KBDLLHOOKSTRUCT) -> bool:
        vk_code = int(event.vkCode)
        self._sync_foreground_window()
        with self._state_lock:
            was_pressed = vk_code in self._pressed_vks
            self._pressed_vks.add(vk_code)

        # Check pause hotkey first (can toggle pause or resume even when paused!)
        if not was_pressed and not self._altgr_active() and self._is_pause_hotkey_match(vk_code):
            self.toggle_pause()
            with self._state_lock:
                self._buffer = ""
                self._pre_lctrl_buffer = ""
            return True

        with self._state_lock:
            if self._paused:
                return False
            has_exclusions = bool(self._excluded_apps)

        if has_exclusions and self.is_app_excluded(self._active_window_name()):
            with self._state_lock:
                self._buffer = ""
                self._pre_lctrl_buffer = ""
            return False

        if self._is_sensitive_context():
            with self._state_lock:
                self._buffer = ""
                self._pre_lctrl_buffer = ""
            return False

        with self._state_lock:
            if vk_code in self._MODIFIER_VKS:
                self._layout_checked_at = 0.0
                if vk_code in self._SHIFT_VKS or vk_code == self.VK_RMENU:
                    if (
                        vk_code == self.VK_RMENU
                        and self.VK_LCONTROL in self._pressed_vks
                        and self._pre_lctrl_buffer
                        and (int(getattr(event, "time", 0)) - self._lctrl_down_time) <= 50
                    ):
                        self._buffer = self._pre_lctrl_buffer
                        self._pre_lctrl_buffer = ""
                elif vk_code == self.VK_LCONTROL and (
                    self._altgr_active() or int(getattr(event, "scanCode", 0)) == 0x21D
                ):
                    pass
                elif vk_code == self.VK_LCONTROL:
                    self._pre_lctrl_buffer = self._buffer
                    self._lctrl_down_time = int(getattr(event, "time", 0))
                    self._buffer = ""
                else:
                    self._pre_lctrl_buffer = ""
                    self._buffer = ""
                return False

            self._pre_lctrl_buffer = ""

            if not was_pressed and not self._altgr_active() and self._trigger_hotkey(vk_code):
                self._buffer = ""
                return True

            if self._has_command_modifier():
                self._buffer = ""
                return False
            if vk_code == self.VK_BACK:
                self._buffer = self._buffer[:-1]
                return False
            if vk_code in self._BUFFER_RESET_VKS:
                self._buffer = ""
                return False

            typed_text = self._event_to_text(event)
            if not typed_text:
                return False

            self._buffer = (self._buffer + typed_text)[-100:]
            snippet = self._matching_keyword()
        if snippet is None:
            return False

        if self._expand_keyword(snippet, typed_text):
            with self._state_lock:
                self._buffer = ""
            return True
        return False

    def _matching_keyword(self) -> Snippet | None:
        buffer_value = self._buffer if self._case_sensitive else self._buffer.lower()
        matches: list[tuple[int, Snippet]] = []
        for snippet in self._snippets:
            if not snippet.enabled or snippet.trigger_type != "keyword" or not snippet.keyword:
                continue
            keyword = snippet.keyword if self._case_sensitive else snippet.keyword.lower()
            if buffer_value.endswith(keyword):
                if snippet.word_boundary:
                    idx = len(buffer_value) - len(keyword)
                    if idx > 0 and (buffer_value[idx - 1].isalnum() or buffer_value[idx - 1] == "_"):
                        continue
                matches.append((len(keyword), snippet))
        if not matches:
            return None
        return max(matches, key=lambda item: item[0])[1]

    def _expand_keyword(self, snippet: Snippet, final_text: str) -> bool:
        prior_count = max(0, len(snippet.keyword) - len(final_text))
        with self._state_lock:
            visible_prefix = self._buffer[-len(snippet.keyword) : -len(final_text)]
        # Offload expansion and SendInput to the injection worker thread so the
        # low-level hook callback returns immediately, preventing LowLevelHooksTimeout.
        self._injection_queue.put(("keyword", (snippet, prior_count, visible_prefix)))
        return True

    def _trigger_hotkey(self, vk_code: int) -> bool:
        key_name = self._hotkey_name_for_vk(vk_code)
        if not key_name:
            return False

        if self._api_ready and self._running:
            self._reconcile_modifiers()
        with self._state_lock:
            modifiers: list[str] = []
            if self._pressed_vks & self._CTRL_VKS:
                modifiers.append("Ctrl")
            if self._pressed_vks & self._ALT_VKS:
                modifiers.append("Alt")
            if self._pressed_vks & self._SHIFT_VKS:
                modifiers.append("Shift")
            if self._pressed_vks & self._WIN_VKS:
                modifiers.append("Win")
            snippets = list(self._snippets)

        pressed = "+".join(modifiers + [key_name])

        for snippet in snippets:
            if not snippet.enabled or snippet.trigger_type != "hotkey" or not snippet.hotkey:
                continue
            if self.normalize_hotkey(snippet.hotkey) != self.normalize_hotkey(pressed):
                continue
            # Offload injection to the worker thread so hook proc returns immediately.
            self._injection_queue.put(("hotkey", snippet))
            return True
        return False

    @staticmethod
    def normalize_hotkey(value: str) -> str:
        # Shared normalizer lives in models so duplicate detection and
        # trigger matching can never diverge.
        return normalize_hotkey(value)

    def _hotkey_name_for_vk(self, vk_code: int) -> str | None:
        if ord("0") <= vk_code <= ord("9") or ord("A") <= vk_code <= ord("Z"):
            return chr(vk_code)
        if self.VK_F1 <= vk_code <= self.VK_F24:
            return f"F{vk_code - self.VK_F1 + 1}"
        return self._SPECIAL_HOTKEY_NAMES.get(vk_code)

    def _has_command_modifier(self) -> bool:
        if self._api_ready and self._running:
            self._reconcile_modifiers()
        if self._pressed_vks & self._WIN_VKS:
            return True
        if self._altgr_active():
            return False
        return bool(self._pressed_vks & (self._CTRL_VKS | self._ALT_VKS))

    def _altgr_active(self) -> bool:
        # AltGr arrives as VK_RMENU; on most layouts Windows also synthesizes
        # a left-Ctrl, but some layouts/drivers deliver RMENU alone. Treat any
        # RMENU press as AltGr so non-US users get correct characters and
        # working hotkeys (plain right-Alt users lose Alt-combos, matching
        # how Windows itself treats AltGr keys).
        return self.VK_RMENU in self._pressed_vks

    def _event_to_text(self, event: KBDLLHOOKSTRUCT) -> str | None:
        assert self._user32 is not None
        keyboard_state = (ctypes.c_ubyte * 256)()
        self._user32.GetKeyboardState(keyboard_state)

        shift_state = self._user32.GetAsyncKeyState(self.VK_SHIFT)
        if isinstance(shift_state, int) and not isinstance(shift_state, bool) and (shift_state & 0x8000):
            keyboard_state[self.VK_SHIFT] |= 0x80
            keyboard_state[self.VK_LSHIFT] |= 0x80
        caps_state = self._user32.GetAsyncKeyState(0x14)  # VK_CAPITAL
        if isinstance(caps_state, int) and not isinstance(caps_state, bool) and (caps_state & 0x0001):
            keyboard_state[0x14] |= 0x01

        for vk_code in self._pressed_vks:
            if 0 <= vk_code < 256:
                keyboard_state[vk_code] |= 0x80
        if self._pressed_vks & self._SHIFT_VKS:
            keyboard_state[self.VK_SHIFT] |= 0x80
        if self._pressed_vks & self._CTRL_VKS:
            keyboard_state[self.VK_CONTROL] |= 0x80
        if self._pressed_vks & self._ALT_VKS:
            keyboard_state[self.VK_MENU] |= 0x80
        keyboard_state[int(event.vkCode)] |= 0x80

        output = ctypes.create_unicode_buffer(8)
        count = self._user32.ToUnicodeEx(
            int(event.vkCode),
            int(event.scanCode),
            keyboard_state,
            output,
            len(output),
            self.TO_UNICODE_NO_STATE_CHANGE,
            self._current_layout(),
        )
        if count <= 0:
            return None
        return "".join(output[:count])

    def _current_layout(self) -> int:
        """Cached foreground-window keyboard layout.

        GetForegroundWindow + layout lookup on every keystroke adds measurable
        latency inside the low-level hook. Re-resolve when focus moves to another
        window, periodically (every 0.25s), or immediately upon layout-switching keys.
        """
        assert self._user32 is not None
        now = time.time()
        hwnd = self._user32.GetForegroundWindow()
        with self._state_lock:
            if hwnd != self._layout_hwnd or (now - self._layout_checked_at) >= 0.25:
                thread_id = self._user32.GetWindowThreadProcessId(hwnd, None)
                layout = self._user32.GetKeyboardLayout(thread_id or 0)
                self._layout_hwnd = hwnd
                self._layout = int(layout)
                self._layout_checked_at = now
            return self._layout


    def _send_text(self, text: str) -> bool:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        inputs: list[INPUT] = []
        for character in normalized:
            if character == "\n":
                inputs.extend(self._virtual_key_inputs(self.VK_RETURN))
                continue
            if character == "\t":
                inputs.extend(self._virtual_key_inputs(self.VK_TAB))
                continue
            encoded = character.encode("utf-16-le")
            for offset in range(0, len(encoded), 2):
                scan_code = int.from_bytes(encoded[offset : offset + 2], "little")
                inputs.append(self._keyboard_input(0, scan_code, self.KEYEVENTF_UNICODE))
                inputs.append(
                    self._keyboard_input(
                        0,
                        scan_code,
                        self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP,
                    )
                )
        return self._send_inputs(inputs)

    def _send_virtual_key(self, vk_code: int, count: int = 1) -> bool:
        inputs: list[INPUT] = []
        for _ in range(count):
            inputs.extend(self._virtual_key_inputs(vk_code))
        return self._send_inputs(inputs)

    def _virtual_key_inputs(self, vk_code: int) -> list[INPUT]:
        return [
            self._keyboard_input(vk_code, 0, 0),
            self._keyboard_input(vk_code, 0, self.KEYEVENTF_KEYUP),
        ]

    @staticmethod
    def _keyboard_input(vk_code: int, scan_code: int, flags: int) -> INPUT:
        item = INPUT()
        item.type = WindowsBackend.INPUT_KEYBOARD
        item.ki = KEYBDINPUT(
            wVk=vk_code,
            wScan=scan_code,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        )
        return item

    def _send_inputs(self, inputs: list[INPUT]) -> bool:
        if not inputs:
            return True
        if self._user32 is None:
            return False

        for start in range(0, len(inputs), 128):
            batch = inputs[start : start + 128]
            array_type = INPUT * len(batch)
            array = array_type(*batch)
            sent = self._user32.SendInput(
                len(batch),
                array,
                ctypes.sizeof(INPUT),
            )
            if sent != len(batch):
                return False
        return True

    def _set_capability_failure(self, message: str) -> None:
        self.capability_report.typed_expansion_supported = False
        self.capability_report.global_hotkeys_supported = False
        self.capability_report.status_message = message
        self.status_changed.emit(message)
