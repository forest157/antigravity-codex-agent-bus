"""On-demand desktop HUD controller invoked from the host-side MCP server."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import BusConfig


HUD_WINDOW_TITLE = "Agent Bus HUD"
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_TERMINATE = 0x0001
_WM_CLOSE = 0x0010
_SW_SHOWNORMAL = 1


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
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    proc = subprocess.Popen(argv, **popen_kwargs)

    # Distinguish "process started" from "window ready & visible" (poll up to 3.0s).
    deadline = time.monotonic() + 3.0
    hwnd = 0
    visible = False
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            return {
                **hud_status(cfg),
                "ok": False,
                "state": "exited_early",
                "returncode": rc,
                "message": f"悬浮窗进程启动后异常退出（exit code {rc}）。",
            }
        hwnd, visible = find_hud_window()
        if hwnd and visible:
            break
        time.sleep(0.1)

    pid_file = hud_dir / "hud.pid"
    if not pid_file.exists() and proc.poll() is None:
        try:
            pid_file.write_text(str(proc.pid), encoding="ascii")
        except OSError:
            pass

    final = hud_status(cfg)
    final["pid"] = final["pid"] or proc.pid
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
        "message": f"悬浮窗进程已启动（PID: {final['pid']}），窗口初始化中。",
    }


def hud_stop(cfg: BusConfig) -> dict[str, Any]:
    st = hud_status(cfg)
    hud_dir = Path(st["hud_dir"]) if st["hud_dir"] else None
    pid_file = (hud_dir / "hud.pid") if hud_dir else None
    pid = st["pid"]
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
