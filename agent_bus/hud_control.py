"""On-demand desktop HUD controller invoked from the host-side MCP server."""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from .config import BusConfig


HUD_WINDOW_TITLE = "Agent Bus HUD"
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_TERMINATE = 0x0001
_WM_CLOSE = 0x0010
_SW_SHOWNORMAL = 1
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_LOCAL_SERVER = 0x4
_SWC_DESKTOP = 8
_SWFO_NEEDDISPATCH = 1
_CSIDL_DESKTOP = 0
_SVGIO_BACKGROUND = 0
_VT_EMPTY = 0
_VT_I4 = 3
_VT_BSTR = 8
_DISPATCH_METHOD = 1
_LOCALE_USER_DEFAULT = 0x0400


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


if ctypes.sizeof(ctypes.c_void_p) == 8:
    class _VARIANT(ctypes.Structure):
        _fields_ = [
            ("vt", ctypes.c_uint16),
            ("wReserved1", ctypes.c_uint16),
            ("wReserved2", ctypes.c_uint16),
            ("wReserved3", ctypes.c_uint16),
            ("val", ctypes.c_int64),
            ("pad", ctypes.c_int64),
        ]
else:
    class _VARIANT(ctypes.Structure):
        _fields_ = [
            ("vt", ctypes.c_uint16),
            ("wReserved1", ctypes.c_uint16),
            ("wReserved2", ctypes.c_uint16),
            ("wReserved3", ctypes.c_uint16),
            ("val", ctypes.c_int64),
        ]


class _DISPPARAMS(ctypes.Structure):
    _fields_ = [
        ("rgvarg", ctypes.POINTER(_VARIANT)),
        ("rgdispidNamedArgs", ctypes.POINTER(ctypes.c_long)),
        ("cArgs", ctypes.c_uint),
        ("cNamedArgs", ctypes.c_uint),
    ]


def _com_vcall(ptr: ctypes.c_void_p, index: int, restype: Any, *argtypes: Any) -> Any:
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


def _com_release(ptr: ctypes.c_void_p | None) -> None:
    if ptr and ptr.value:
        try:
            _com_vcall(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


def _spawn_via_explorer_shell(file_path: str, args_str: str, working_dir: str) -> bool:
    """Launch a Windows GUI executable through desktop explorer.exe (ShellExecInExplorerProcess).

    This runs the child under explorer.exe outside the MCP host's process tree and Job Object,
    so IDE reloads or MCP server restarts never terminate the floating HUD.
    """
    if os.name != "nt":
        return False

    ole32 = ctypes.windll.ole32
    oleaut32 = ctypes.windll.oleaut32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    oleaut32.SysAllocString.argtypes = [ctypes.c_wchar_p]
    oleaut32.SysAllocString.restype = ctypes.c_void_p
    oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    oleaut32.SysFreeString.restype = None

    clsid_shell_windows = _GUID.from_str("{9BA05972-F6A8-11CF-A442-00A0C90A8F39}")
    iid_shell_windows = _GUID.from_str("{85CB6900-4D95-11CF-960C-0080C7F4EE85}")
    iid_service_provider = _GUID.from_str("{6D5140C1-7436-11CE-8034-00AA006009FA}")
    sid_top_level_browser = _GUID.from_str("{4C96BE40-915C-11CF-99D3-00AA004AE837}")
    iid_shell_browser = _GUID.from_str("{000214E2-0000-0000-C000-000000000046}")
    iid_dispatch = _GUID.from_str("{00020400-0000-0000-C000-000000000046}")
    iid_shell_folder_view_dual = _GUID.from_str("{E7A1AF80-4D96-11CF-960C-0080C7F4EE85}")
    iid_null = _GUID()

    co_hr = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    should_uninit = co_hr in (0, 1)  # S_OK or S_FALSE
    # RPC_E_CHANGED_MODE (0x80010106) means COM is already initialized on this thread; still usable.
    if co_hr < 0 and (co_hr & 0xFFFFFFFF) != 0x80010106:
        return False

    com_ptrs: list[ctypes.c_void_p] = []
    bstrs: list[int] = []
    try:
        psw = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid_shell_windows),
            None,
            _CLSCTX_LOCAL_SERVER,
            ctypes.byref(iid_shell_windows),
            ctypes.byref(psw),
        )
        if hr < 0 or not psw.value:
            return False
        com_ptrs.append(psw)

        vt_loc = _VARIANT(vt=_VT_I4, val=_CSIDL_DESKTOP)
        vt_empty = _VARIANT(vt=_VT_EMPTY, val=0)
        hwnd = ctypes.c_long(0)
        pdisp = ctypes.c_void_p()
        find_sw = _com_vcall(
            psw,
            15,
            ctypes.c_long,
            ctypes.POINTER(_VARIANT),
            ctypes.POINTER(_VARIANT),
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_long),
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = find_sw(
            psw,
            ctypes.byref(vt_loc),
            ctypes.byref(vt_empty),
            _SWC_DESKTOP,
            ctypes.byref(hwnd),
            _SWFO_NEEDDISPATCH,
            ctypes.byref(pdisp),
        )
        if hr < 0 or not pdisp.value:
            return False
        com_ptrs.append(pdisp)

        psp = ctypes.c_void_p()
        qi = _com_vcall(pdisp, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
        if qi(pdisp, ctypes.byref(iid_service_provider), ctypes.byref(psp)) < 0 or not psp.value:
            return False
        com_ptrs.append(psp)

        psb = ctypes.c_void_p()
        qs = _com_vcall(
            psp, 3, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
        )
        if qs(psp, ctypes.byref(sid_top_level_browser), ctypes.byref(iid_shell_browser), ctypes.byref(psb)) < 0 or not psb.value:
            return False
        com_ptrs.append(psb)

        psv = ctypes.c_void_p()
        qasv = _com_vcall(psb, 15, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        if qasv(psb, ctypes.byref(psv)) < 0 or not psv.value:
            return False
        com_ptrs.append(psv)

        pdisp_bg = ctypes.c_void_p()
        gio = _com_vcall(
            psv, 15, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
        )
        if gio(psv, _SVGIO_BACKGROUND, ctypes.byref(iid_dispatch), ctypes.byref(pdisp_bg)) < 0 or not pdisp_bg.value:
            return False
        com_ptrs.append(pdisp_bg)

        pfvd = ctypes.c_void_p()
        qi_bg = _com_vcall(pdisp_bg, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
        if qi_bg(pdisp_bg, ctypes.byref(iid_shell_folder_view_dual), ctypes.byref(pfvd)) < 0 or not pfvd.value:
            return False
        com_ptrs.append(pfvd)

        pdisp_app = ctypes.c_void_p()
        get_app = _com_vcall(pfvd, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        if get_app(pfvd, ctypes.byref(pdisp_app)) < 0 or not pdisp_app.value:
            return False
        com_ptrs.append(pdisp_app)

        # Invoke ShellExecute(File, vArgs, vDir, vOperation, vShow) via IDispatch (ABI-safe on x64/x86).
        method_name = ctypes.c_wchar_p("ShellExecute")
        dispid = ctypes.c_long(0)
        get_ids = _com_vcall(
            pdisp_app,
            5,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.c_uint,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_long),
        )
        if get_ids(pdisp_app, ctypes.byref(iid_null), ctypes.byref(method_name), 1, _LOCALE_USER_DEFAULT, ctypes.byref(dispid)) < 0:
            return False

        def alloc_bstr(text: str) -> int:
            ptr = int(oleaut32.SysAllocString(text) or 0)
            if ptr:
                bstrs.append(ptr)
            return ptr

        # IDispatch::Invoke passes arguments in reverse order: [vShow, vOperation, vDir, vArgs, File]
        vargs = (_VARIANT * 5)(
            _VARIANT(vt=_VT_I4, val=_SW_SHOWNORMAL),
            _VARIANT(vt=_VT_BSTR, val=alloc_bstr("open")),
            _VARIANT(vt=_VT_BSTR, val=alloc_bstr(working_dir)),
            _VARIANT(vt=_VT_BSTR, val=alloc_bstr(args_str)),
            _VARIANT(vt=_VT_BSTR, val=alloc_bstr(file_path)),
        )
        dp = _DISPPARAMS(rgvarg=vargs, rgdispidNamedArgs=None, cArgs=5, cNamedArgs=0)
        invoke = _com_vcall(
            pdisp_app,
            6,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.c_uint32,
            ctypes.c_uint16,
            ctypes.POINTER(_DISPPARAMS),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        hr = invoke(pdisp_app, dispid.value, ctypes.byref(iid_null), _LOCALE_USER_DEFAULT, _DISPATCH_METHOD, ctypes.byref(dp), None, None, None)
        return hr >= 0
    except Exception:
        return False
    finally:
        for b in bstrs:
            try:
                oleaut32.SysFreeString(ctypes.c_void_p(b))
            except Exception:
                pass
        for ptr in reversed(com_ptrs):
            _com_release(ptr)
        if should_uninit:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass


def _spawn_via_breakaway_trampoline(py_exe: str, argv: list[str], cwd: Path) -> bool:
    """Fallback Windows detach via a short-lived trampoline breaking out of parent PID / Job."""
    if os.name != "nt":
        return False
    trampoline = (
        "import json, subprocess, sys; "
        "argv = json.loads(sys.argv[1]); cwd = sys.argv[2]; "
        "si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW; si.wShowWindow = 1; "
        "subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
        "stderr=subprocess.DEVNULL, close_fds=True, startupinfo=si, "
        "creationflags=0x00000008 | 0x00000200)"
    )
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = _SW_SHOWNORMAL
    for flags in (
        _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP | _CREATE_BREAKAWAY_FROM_JOB,
        _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP,
    ):
        try:
            proc = subprocess.Popen(
                [py_exe, "-c", trampoline, json.dumps(argv), str(cwd)],
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                startupinfo=si,
                creationflags=flags,
            )
            proc.wait(timeout=3.0)
            if proc.returncode == 0:
                return True
        except Exception:
            continue
    return False


def get_current_desktop_name() -> str | None:
    """Return the active Win32 desktop name (e.g. 'Default' or 'exebox-...'), or None on non-Windows."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hdesk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        if not hdesk:
            return None
        buf = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_uint(0)
        ok = user32.GetUserObjectInformationW(hdesk, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed))
        return buf.value if ok else None
    except Exception:
        return None


def find_hud_window() -> tuple[int, bool]:
    """Return (hwnd, is_visible) for the Agent Bus HUD top-level window on Windows."""
    if os.name != "nt":
        return 0, False
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.FindWindowW(None, HUD_WINDOW_TITLE))
        if not hwnd:
            return 0, False
        visible = bool(user32.IsWindowVisible(hwnd))
        return hwnd, visible
    except Exception:
        return 0, False


def get_window_pid(hwnd: int) -> int | None:
    """Return the owning process ID for a Windows HWND, or None."""
    if os.name != "nt" or not hwnd:
        return None
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        pid = ctypes.c_uint32(0)
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        return int(pid.value) if pid.value else None
    except Exception:
        return None


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == _STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _terminate_pid(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
            if not handle:
                return False
            try:
                return bool(kernel32.TerminateProcess(handle, 0))
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 15)
        return True
    except OSError:
        return False


def resolve_hud_dir(cfg: BusConfig) -> Path | None:
    """Locate the installed HUD root directory containing hud_prototype/main.py."""
    candidates: list[Path] = []
    if cfg.hud_dir:
        candidates.append(Path(os.path.expandvars(os.path.expanduser(cfg.hud_dir))))
    # Sibling deployment layout: <tools>/agent-bus-mcp alongside <tools>/agent-bus-hud
    candidates.append(cfg.base_dir.parent / "agent-bus-hud")
    # Monorepo / workspace dev layout
    candidates.append(cfg.base_dir)

    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if (resolved / "hud_prototype" / "main.py").is_file():
            return resolved
    return None


def resolve_hud_python() -> str | None:
    """Locate a Python interpreter that has PyQt5 installed, preferring pythonw.exe on Windows."""
    # Fast path: the MCP server's own Python interpreter already has PyQt5 in most setups.
    if importlib.util.find_spec("PyQt5.QtCore") is not None:
        exe = Path(sys.executable)
        if os.name == "nt":
            pythonw = exe.with_name("pythonw.exe")
            if pythonw.is_file():
                return str(pythonw)
        return str(exe)

    # Fallback: probe PATH python binaries cleanly
    probe = "import sys; from PyQt5 import QtCore; assert sys.version_info >= (3, 10); print(sys.executable)"
    for name in ("python", "python3"):
        found = shutil.which(name)
        if not found:
            continue
        try:
            proc = subprocess.run(
                [found, "-c", probe],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
                shell=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                exe = Path(proc.stdout.strip().splitlines()[0].strip())
                if os.name == "nt":
                    pythonw = exe.with_name("pythonw.exe")
                    if pythonw.is_file():
                        return str(pythonw)
                return str(exe)
        except OSError:
            continue
    return None


def _read_pid_file(pid_file: Path) -> int | None:
    try:
        if not pid_file.is_file():
            return None
        raw = pid_file.read_text(encoding="utf-8", errors="replace").strip()
        return int(raw) if raw.isdigit() else None
    except OSError:
        return None


def _remove_pid_file(pid_file: Path) -> None:
    try:
        if pid_file.exists():
            pid_file.unlink()
    except OSError:
        pass


def hud_status(cfg: BusConfig) -> dict[str, Any]:
    hud_dir = resolve_hud_dir(cfg)
    desktop = get_current_desktop_name()
    interactive = desktop is None or desktop.lower() == "default"
    hwnd, visible = find_hud_window()

    pid: int | None = None
    running = False
    if hud_dir is not None:
        pid_file = hud_dir / "hud.pid"
        candidate_pid = _read_pid_file(pid_file)
        if candidate_pid is not None and is_pid_alive(candidate_pid):
            pid = candidate_pid
            running = True
        elif candidate_pid is not None:
            _remove_pid_file(pid_file)

    if hwnd and visible:
        running = True
        if pid is None:
            pid = get_window_pid(hwnd)

    return {
        "installed": hud_dir is not None,
        "hud_dir": str(hud_dir) if hud_dir else None,
        "running": running,
        "pid": pid,
        "window_hwnd": hwnd,
        "window_visible": visible,
        "desktop": desktop or "non-windows",
        "interactive_desktop": interactive,
    }


def hud_start(cfg: BusConfig, *, demo: bool = False) -> dict[str, Any]:
    st = hud_status(cfg)
    if not st["installed"] or not st["hud_dir"]:
        raise FileNotFoundError(
            "未找到已安装的桌面悬浮窗（hud_prototype/main.py）。"
            "请先运行 `python scripts/deploy_production.py --with-hud` 或在 config.json 中配置 `hud_dir`。"
        )
    hud_dir = Path(st["hud_dir"])

    if not st["interactive_desktop"]:
        return {
            **st,
            "ok": False,
            "state": "non_interactive_desktop",
            "message": (
                f"当前 MCP 宿主运行在非交互桌面（{st['desktop']}），无法直接向主屏幕弹窗。"
                f"请在本地普通终端手动运行：{hud_dir / 'hud_prototype' / 'launch_hud.ps1'} -Detached"
            ),
        }

    if st["running"]:
        return {
            **st,
            "ok": True,
            "state": "already_running",
            "message": f"悬浮窗已在运行中（PID: {st['pid'] or '未知'}，窗口可见: {st['window_visible']}）。",
        }

    py_exe = resolve_hud_python()
    if not py_exe:
        raise FileNotFoundError("未找到安装有 PyQt5 的 Python 3.10+ 解释器，无法启动桌面悬浮窗。")

    argv = [py_exe, "-m", "hud_prototype.main", "--db", "auto"]
    if demo:
        argv.append("--demo")

    launch_mode = "direct_popen"
    proc: subprocess.Popen[Any] | None = None
    if os.name == "nt":
        args_str = subprocess.list2cmdline(argv[1:])
        if _spawn_via_explorer_shell(py_exe, args_str, str(hud_dir)):
            launch_mode = "explorer_shell"
        elif _spawn_via_breakaway_trampoline(py_exe, argv, hud_dir):
            launch_mode = "breakaway_trampoline"

    if launch_mode == "direct_popen":
        popen_kwargs: dict[str, Any] = {
            "cwd": str(hud_dir),
            # Strictly isolate stdio so the GUI child NEVER inherits MCP JSON-RPC stdin/stdout pipes!
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = _SW_SHOWNORMAL
            popen_kwargs["startupinfo"] = si
            popen_kwargs["creationflags"] = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(argv, **popen_kwargs)

    # Distinguish "process started" from "window ready & visible" (poll up to 3.5s).
    deadline = time.monotonic() + 3.5
    hwnd = 0
    visible = False
    while time.monotonic() < deadline:
        if proc is not None:
            rc = proc.poll()
            if rc is not None:
                return {
                    **hud_status(cfg),
                    "ok": False,
                    "state": "exited_early",
                    "launch_mode": launch_mode,
                    "returncode": rc,
                    "message": f"悬浮窗进程启动后异常退出（exit code {rc}）。",
                }
        hwnd, visible = find_hud_window()
        if hwnd and visible:
            break
        time.sleep(0.1)

    pid_file = hud_dir / "hud.pid"
    real_pid = get_window_pid(hwnd) if hwnd else None
    if real_pid is None and proc is not None and proc.poll() is None:
        real_pid = proc.pid
    if real_pid is not None and not pid_file.exists():
        try:
            pid_file.write_text(str(real_pid), encoding="ascii")
        except OSError:
            pass

    final = hud_status(cfg)
    final["pid"] = final["pid"] or real_pid
    final["launch_mode"] = launch_mode
    if hwnd and visible:
        return {
            **final,
            "ok": True,
            "state": "started_visible",
            "message": f"桌面纸飞机悬浮窗已启动并在主桌面显示（PID: {final['pid']}）。",
        }
    return {
        **final,
        "ok": True,
        "state": "started_pending_window",
        "message": f"悬浮窗进程已启动（PID: {final['pid'] or '初始化中'}），窗口初始化中。",
    }


def hud_stop(cfg: BusConfig) -> dict[str, Any]:
    st = hud_status(cfg)
    hud_dir = Path(st["hud_dir"]) if st["hud_dir"] else None
    pid_file = (hud_dir / "hud.pid") if hud_dir else None
    pid = st["pid"] or (get_window_pid(st["window_hwnd"]) if st["window_hwnd"] else None)
    hwnd = st["window_hwnd"]

    if not st["running"] and not hwnd:
        if pid_file:
            _remove_pid_file(pid_file)
        return {
            **st,
            "ok": True,
            "state": "not_running",
            "message": "桌面悬浮窗当前未运行。",
        }

    # Try graceful WM_CLOSE first so HudWindow.closeEvent cleans up timers and hud.pid.
    if os.name == "nt" and hwnd:
        try:
            ctypes.windll.user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
        except Exception:
            pass

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        still_alive = (pid is not None and is_pid_alive(pid)) or bool(find_hud_window()[0])
        if not still_alive:
            break
        time.sleep(0.08)

    if pid is not None and is_pid_alive(pid):
        _terminate_pid(pid)
        time.sleep(0.1)

    if pid_file:
        _remove_pid_file(pid_file)

    after = hud_status(cfg)
    return {
        **after,
        "ok": not after["running"],
        "state": "stopped" if not after["running"] else "stop_failed",
        "message": (
            f"已关闭桌面悬浮窗（原 PID: {pid or '未知'}）。"
            if not after["running"]
            else f"尝试关闭悬浮窗（PID: {pid}）未完全退出，请手动点击悬浮窗 × 关闭。"
        ),
    }
