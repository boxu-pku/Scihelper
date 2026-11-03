"""backend/routers/tasks.py — 手动待办（2026-10-27 待办页重制）。

数据在 userdata.json tasks[]（与老版/速记同源，双活互见）。
分类两类：daily 日常事务 / research 科研任务；紧急度 0/1/2；截止 YYYY-MM-DD 可选。
"""
from __future__ import annotations

import os
from datetime import date

from fastapi import APIRouter, Request

from backend import config
from backend.domain import data
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


def _due_stats(tasks: list) -> dict:
    """到期统计（提醒横幅/徽标口径）：未完成且 due <= 今天。"""
    today = date.today().isoformat()
    open_t = [t for t in tasks if not t.get("done")]
    due_today = sum(1 for t in open_t if t.get("due") == today)
    overdue = sum(1 for t in open_t if t.get("due") and t["due"] < today)
    return {"today": today, "due_today": due_today, "overdue": overdue}


@router.get("/api/tasks")
def api_tasks():
    with data._lock:
        tasks = list(data.load().get("tasks", []))
    return lit_json({"tasks": tasks, **_due_stats(tasks)})


@router.post("/api/tasks")
async def api_tasks_post(request: Request):
    try:
        b = await _body(request)
        act = b.get("action")
        if act == "add":
            if not str(b.get("text") or "").strip():
                raise ValueError("待办内容为空")
            t = data.task_add(b.get("text"), b.get("cat") or "daily",
                              b.get("urgency") or 0, b.get("due") or "",
                              b.get("note") or "", b.get("color") or "",
                              b.get("minutes") or "")
        elif act == "update":
            if not b.get("id"):
                raise ValueError("缺少 id")
            data.task_update(str(b["id"]), b.get("patch") or {})
        elif act == "toggle":
            if not b.get("id"):
                raise ValueError("缺少 id")
            data.task_toggle(str(b["id"]))
        elif act == "remove":
            if not b.get("id"):
                raise ValueError("缺少 id")
            data.task_remove(str(b["id"]))
        elif act == "open":
            return lit_json(_open_task_link(str(b.get("id") or "")))
        else:
            raise ValueError("未知操作: " + str(act))
        with data._lock:
            tasks = list(data.load().get("tasks", []))
        return lit_json({"ok": True, "tasks": tasks, **_due_stats(tasks)})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


def _open_task_link(tid):
    """打开任务的结果链接（2026-10-27 支持库外绝对路径）。

    按 id 打开 userdata 已登记的 link——服务端不接收路径参数，无任意打开面。
    相对路径=库内（safe_realpath + WPS）；绝对路径=本机（存在性校验 + 系统默认程序）。
    """
    import os
    from backend.platform_win import open_folder, open_with_wps
    from backend.safepath import safe_realpath
    with data._lock:
        task = next((t for t in data.load().get("tasks", []) if t.get("id") == tid), None)
    if task is None:
        raise ValueError("待办不存在: " + tid)
    link = str(task.get("link") or "")
    if not link:
        raise ValueError("该待办未设置结果链接")
    if link.startswith("//") or (len(link) > 2 and link[1:2] == ":" and link[2:3] == "/"):
        full = os.path.realpath(link)
        if not os.path.exists(full):
            raise ValueError("路径不存在: " + link)
        if os.path.isdir(full):
            ok, err = open_folder(full)
            return {"ok": ok, "error": err}
        try:
            os.startfile(full)   # 库外文件：系统默认程序（不强制 WPS）
            return {"ok": True, "error": ""}
        except OSError as e:
            return {"ok": False, "error": str(e)}
    full = safe_realpath(link)
    if not full or not os.path.exists(full):
        raise ValueError("库内路径不存在: " + link)
    if os.path.isdir(full):
        ok, err = open_folder(full)
        return {"ok": ok, "error": err}
    ok, err = open_with_wps(full)
    return {"ok": ok, "error": err}


@router.get("/api/pickfile")
def api_pickfile(request: Request):
    """系统文件/文件夹选择对话框（结果链接指向库外用）。

    独立 PowerShell 进程弹 WinForms 对话框（-STA），服务进程零风险。
    2026-10-27 修复：①CREATE_NO_WINDOW——不再闪黑色控制台；
    ②P/Invoke SetProcessDPIAware——高分屏下对话框不再模糊。
    取消/超时返回空路径。?type=dir 为文件夹选择。
    """
    import subprocess
    dpi = ("Add-Type -MemberDefinition '[DllImport(\"user32.dll\")]"
           " public static extern bool SetProcessDPIAware();' -Name Native -Namespace Win;"
           " [Win.Native]::SetProcessDPIAware() | Out-Null; ")
    kind = request.query_params.get("type") or "file"
    if kind == "dir":
        ps = (dpi
              + "Add-Type -AssemblyName System.Windows.Forms | Out-Null;"
              "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
              "$d.Description = '选择文件夹';"
              "$d.ShowNewFolderButton = $false;"
              "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK)"
              "{ Write-Output $d.SelectedPath }")
    else:
        multi = "$d.Multiselect = $true;" if request.query_params.get("multi") == "1" else ""
        # 待办结果链接可选任意成果文件；收件箱仍默认 PDF 优先。filter 只切换固定白名单文案。
        file_filter = ("所有文件|*.*|PDF 文献|*.pdf" if request.query_params.get("filter") == "all"
                       else "PDF 文献|*.pdf|所有文件|*.*")
        ps = (dpi
              + "Add-Type -AssemblyName System.Windows.Forms | Out-Null;"
              "$d = New-Object System.Windows.Forms.OpenFileDialog;"
              "$d.Title = '选择文件'; $d.CheckFileExists = $true;" + multi +
              "$d.Filter = '" + file_filter + "';"
              "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK)"
              "{ $d.FileNames | ForEach-Object { Write-Output $_ } }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                           capture_output=True, text=True, timeout=600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = [l.strip() for l in (r.stdout or "").strip().splitlines() if l.strip()]
        path = lines[-1] if lines else ""
    except Exception:
        path, lines = "", []
    return lit_json({"path": path, "paths": lines})   # paths=多选全集（收件箱批量导入用）


# ------------------------------------------------ 悬浮窗开机自启（2026-11-01）

_AS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_AS_NAME = "LitTodoFloat"


def _as_cmd() -> str:
    """Run 键命令：wscript 隐形拉起 待办悬浮窗.vbs（与桌面快捷方式同一链路）。"""
    vbs = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "待办悬浮窗.vbs"))
    if not os.path.isfile(vbs):
        raise ValueError("找不到 待办悬浮窗.vbs")
    return 'wscript.exe "%s"' % vbs


@router.get("/api/float/autostart")
def api_float_autostart_get():
    """查询悬浮窗开机自启状态（HKCU Run 键）。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AS_KEY) as k:
            cmd, _ = winreg.QueryValueEx(k, _AS_NAME)
        return lit_json({"enabled": True, "cmd": cmd})
    except FileNotFoundError:
        return lit_json({"enabled": False, "cmd": ""})
    except OSError as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/float/autostart")
async def api_float_autostart_post(request: Request):
    """开/关悬浮窗开机自启：写/删 HKCU Run 键（当前用户，无需管理员）。"""
    try:
        b = await _body(request)
        import winreg
        if b.get("on"):
            cmd = _as_cmd()
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AS_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, _AS_NAME, 0, winreg.REG_SZ, cmd)
            return lit_json({"ok": True, "enabled": True, "cmd": cmd})
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AS_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, _AS_NAME)
        return lit_json({"ok": True, "enabled": False, "cmd": ""})
    except FileNotFoundError:
        return lit_json({"ok": True, "enabled": False, "cmd": ""})   # 删不存在的键=已关
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.get("/api/browse")
def api_browse(request: Request):
    """库内目录浏览（待办结果链接选择器用）：列一层子目录与文件。"""
    from urllib.parse import unquote
    from backend.safepath import safe_realpath
    rel = unquote(str(request.query_params.get("path") or "")).replace("\\", "/")
    full = safe_realpath(rel)
    if not full or not os.path.isdir(full):
        return lit_json({"error": "目录不存在或越界"}, 404)
    root = str(config.library_root())
    dirs, files = [], []
    try:
        names = sorted(os.listdir(full))
    except OSError as e:
        return lit_json({"error": str(e)}, 500)
    for n in names:
        if n.startswith("."):
            continue
        fp = os.path.join(full, n)
        rel_now = os.path.relpath(fp, root).replace("\\", "/")
        if os.path.isdir(fp):
            dirs.append({"name": n, "path": rel_now})
        elif os.path.isfile(fp):
            st = os.stat(fp)
            files.append({"name": n, "path": rel_now, "size": st.st_size})
    return lit_json({"current": rel, "dirs": dirs[:200], "files": files[:300],
                     "truncated": len(dirs) > 200 or len(files) > 300})
