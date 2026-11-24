"""backend/domain/ailib.py — AI 库内文件工具（2026-11-23，用户反馈"AI 权限太低，
整理收件箱都会卡住，在 Zcode 里不会有这样的问题"）。

对标 Zcode 的 Read / Write / Edit / ls / mv / mkdir：AI 可在**文献库内**列目录、
读写文本、读 PDF、移动文件或文件夹、建主题、把东西移入回收站。此前工具表只有
16 个封闭动作（不能建主题、不能挪文件、不能写改 md、看不见收件箱子文件夹），
扫描版与多卷书一类内容必然卡死。

护栏（与权限模式无关，始终生效；逐条确认/完全访问只决定写操作是否先弹确认卡）：
① 路径限定库根内：safepath.safe_realpath（realpath＋前缀校验，防 .. 与 junction 逃逸），
   段列表取真实落点而非输入字符串；
② 隐藏项（. 或 __ 开头）一律不可见、不可写；
③ 应用自身目录 文献库浏览器/ 只读；回收站等系统目录不可写入，唯一例外是把
   _文献回收站/AI移入/ 里的东西移回来（＝撤销回收）；
④ 收件箱索引 _索引.json 只能经收件箱工具修改；库根顶层条目不可移动/回收；
   主题文件夹只能在 文献PDF/ 内改名，不能整体挪走；
⑤ 写/改/追加只允许文本类扩展名，落盘前自动备份到 data/ai_backup/files/（镜像库内路径，每文件 5 份）；
⑥ 移动不覆盖同名目标；移动/回收全部记入 data/ai_backup/_moves.jsonl，undo_moves 按日志撤回；
⑦ 没有永久删除：trash_path 只是移入 _文献回收站/AI移入/；
⑧ Markdown 标题即条目主键（内容简介按「## PDF 文件名」配对）：edit_file/append_file 里
   new 引入了文件中已有的标题行就拒绝——真模型往中间插新节时会把相邻条目的标题复制重。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path

from backend import config
from backend.safepath import safe_realpath

_lock = threading.RLock()

APP_DIR = "文献库浏览器"                       # 应用自身目录（代码＋数据）：只读
TRASH_DIR = "_文献回收站"
AI_TRASH = "AI移入"                            # 回收站内 AI 专用子目录
TOPIC_ROOT = "文献PDF"
INBOX_DIR = "_文献收件箱"
BRIEF_NAME = "内容简介.md"
MASTER_INDEX = "已下载文献总索引.md"
SYSTEM_DIRS = {TRASH_DIR, "_主题回收站", "_回收站", "node_modules", "_report_work"}   # 系统目录：不可写、不可作移动来源
# 注意别把 _重复副本、_系统垃圾（可删） 这类划进来——它们在用户的库里是真实内容文件夹（PHD_thesis 下）
TEXT_WRITE = {".md", ".txt", ".bib", ".tex", ".csv", ".ris"}
TEXT_READ = TEXT_WRITE | {".json", ".yaml", ".yml", ".xml", ".toml", ".ini", ".log", ".csl", ".html"}
MAX_WRITE_BYTES = 2 * 1024 * 1024
_KEEP_BACKUPS = 5
_RESERVED = {"con", "prn", "aux", "nul", *(("com%d" % i) for i in range(1, 10)),
             *(("lpt%d" % i) for i in range(1, 10))}


# ================================================================ 路径解析与护栏

def _hidden(name: str) -> bool:
    return str(name).startswith((".", "__"))


def _resolve(rel) -> tuple:
    """库内相对路径 → (绝对路径, 规范化相对段列表)。越界/含隐藏段 → ValueError。"""
    raw = str(rel or "").strip().replace("\\", "/")
    if re.match(r"^[A-Za-z]:", raw) or raw.startswith("/") or "\x00" in raw:
        raise ValueError("只接受库内相对路径（相对文献库根目录），不接受绝对路径")
    if ".." in raw.split("/"):
        raise ValueError("路径不能含 ..（如 文献PDF/01_xxx/内容简介.md）")
    full = safe_realpath(raw)
    if not full:
        raise ValueError("路径越出文献库或非法：" + raw[:200])
    # 段列表取**真实落点**（realpath 后相对库根），不取输入字符串——否则绝对路径、
    # URL 编码等写法会让"应用目录只读"这类禁区判定落空
    parts = [p for p in _rel_of(full).split("/") if p and p != "."]
    if any(_hidden(p) for p in parts):
        raise ValueError("隐藏或系统路径不对 AI 开放：" + "/".join(parts)[:120])
    return full, parts


def _lib_root() -> str:
    return os.path.realpath(str(config.library_root()))


def _rel_of(full: str) -> str:
    """库内绝对路径 → / 分隔的相对路径（工具返回值统一用它，LLM 可直接回填）。"""
    return os.path.relpath(full, _lib_root()).replace("\\", "/")


def _check_write(parts: list) -> None:
    """写类目标（写文件/建目录/移动的目的地）的禁区判定。"""
    if not parts:
        raise ValueError("不能对文献库根本身执行写操作")
    if parts[0] == APP_DIR:
        raise ValueError("应用自身目录（%s/）只读" % APP_DIR)
    if parts[0] == INBOX_DIR and len(parts) == 2 and parts[1] == "_索引.json":
        raise ValueError("收件箱索引只能经收件箱工具（set_hint / sort_inbox）修改")
    hit = next((p for p in parts if p in SYSTEM_DIRS), "")
    if hit:
        raise ValueError("系统目录不可写入：%s（清理文件请用 trash_path）" % hit)


def _check_source(parts: list, *, from_trash: bool) -> None:
    """移动/回收的来源限制：顶层条目不动；系统目录不可作为来源，唯一例外是把
    _文献回收站/AI移入/ 里的东西移回（from_trash=True，即撤销回收）。"""
    if not parts:
        raise ValueError("不能移动文献库根本身")
    if parts[0] == APP_DIR:
        raise ValueError("应用自身目录（%s/）只读" % APP_DIR)
    if parts[0] in SYSTEM_DIRS:
        if from_trash and parts[0] == TRASH_DIR and len(parts) >= 3 and parts[1] == AI_TRASH:
            return
        raise ValueError("不能从系统目录移动文件：%s" % parts[0])
    if len(parts) == 1:
        raise ValueError("文献库顶层的文件夹/文件不可移动或回收（只整理主题文件夹与收件箱内部）")


def _check_name(name: str) -> str:
    """单个文件/文件夹名的合法性（Windows 保留名与非法字符；防分隔符夹带）。"""
    name = str(name or "").strip()
    if not name or _hidden(name):
        raise ValueError("文件名非法")
    if re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith((".", " ")):
        raise ValueError("文件名非法（含 Windows 不允许的字符）: " + name[:80])
    if name.split(".")[0].lower() in _RESERVED:
        raise ValueError("文件名是 Windows 保留名: " + name)
    return name


def _store_dir() -> Path:
    """AI 写操作的可撤销记录：备份镜像＋移动日志，都在 data/ai_backup/。"""
    return Path(str(config.data_dir())) / "ai_backup"


def _backup(full: str, parts: list) -> str:
    """覆盖/改动前的自动快照（镜像库内路径，每文件留 _KEEP_BACKUPS 份）。失败不阻塞。"""
    try:
        root = _store_dir() / "files"
        dst_dir = root.joinpath(*parts).parent
        dst_dir.mkdir(parents=True, exist_ok=True)
        bak = dst_dir / (parts[-1] + "." + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".bak")
        shutil.copy2(full, bak)
        olds = sorted(dst_dir.glob(parts[-1] + ".*.bak"))
        for old in olds[:-_KEEP_BACKUPS]:
            old.unlink(missing_ok=True)
        return _rel_of(str(bak))
    except OSError:
        return ""


def _log_move(kind: str, src: str, dst: str) -> None:
    try:
        _store_dir().mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "kind": kind,
               "src": _rel_of(src), "dst": _rel_of(dst)}
        with (_store_dir() / "_moves.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _atomic_write(full: str, text: str) -> None:
    tmp = Path(full).with_name(Path(full).name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, full)


def _read_text(full: str) -> str:
    data = Path(full).read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _fmt_size(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    if n >= 1024 * 1024:
        return "%.1f MB" % (n / 1048576)
    if n >= 1024:
        return "%.0f KB" % (n / 1024)
    return "%d B" % n


def _finfo(fp: str) -> str:
    st = os.stat(fp)
    return "%s，%s" % (_fmt_size(st.st_size), datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"))


# ================================================================ 读类

def list_dir(rel="", recursive=False, limit=300) -> str:
    """列文件夹内容（库内相对路径；空=库根）。跳过隐藏项、应用目录与回收站。"""
    full, parts = _resolve(rel)
    if not os.path.isdir(full):
        raise ValueError("不是文件夹或不存在: " + (str(rel) or "/")[:200])
    try:
        limit = max(1, min(800, int(limit or 300)))
    except (TypeError, ValueError):
        limit = 300
    skip = {APP_DIR} | SYSTEM_DIRS
    rows, n_dirs, n_files, truncated = [], 0, 0, False
    for root, dirs, names in os.walk(full):
        dirs[:] = sorted(d for d in dirs if not _hidden(d) and d not in skip)
        depth = len([p for p in os.path.relpath(root, full).split(os.sep) if p != "."])
        indent = "　" * depth
        for d in dirs:
            sub = ""
            try:
                sub = "（文件夹，%d 项）" % len(os.listdir(os.path.join(root, d)))
            except OSError:
                pass
            rows.append("%s📁 %s/%s" % (indent, _rel_of(os.path.join(root, d)), sub))
            n_dirs += 1
            if len(rows) >= limit:
                truncated = True
                break
        if truncated:
            break
        for name in sorted(names):
            if _hidden(name):
                continue
            fp = os.path.join(root, name)
            rows.append("%s· %s  (%s)" % (indent, _rel_of(fp), _finfo(fp)))
            n_files += 1
            if len(rows) >= limit:
                truncated = True
                break
        if truncated or not recursive:
            break
    head = "%s（%d 个子文件夹，%d 个文件%s）" % (
        "/" + "/".join(parts) if parts else "文献库根目录", n_dirs, n_files,
        "，仅列前 %d 项——可指定更深的路径或加 limit" % limit if truncated else "")
    if not rows:
        return head + "（空）"
    return head + "\n" + "\n".join(rows)


def read_file(rel, offset=1, limit=400) -> str:
    """读文本文件的一段（行号从 1 起）；返回原文不带行号，便于 edit_file 逐字符引用。"""
    full, parts = _resolve(rel)
    if not os.path.isfile(full):
        raise ValueError("文件不存在: " + (str(rel) or "")[:200])
    if Path(full).suffix.lower() not in TEXT_READ:
        raise ValueError("只能读文本类文件（md/txt/bib/tex/csv/ris/json…）；PDF 请用 read_pdf")
    if os.path.getsize(full) > 20 * 1024 * 1024:
        raise ValueError("文件过大（>20MB），不读")
    lines = _read_text(full).splitlines()
    try:
        a = max(1, int(offset or 1))
        n = max(1, min(3000, int(limit or 400)))
    except (TypeError, ValueError):
        a, n = 1, 400
    if a > len(lines):
        return "〔%s 共 %d 行〕offset 超出范围" % ("/".join(parts), len(lines))
    b = min(len(lines), a + n - 1)
    return "〔%s｜第 %d–%d 行，共 %d 行〕\n%s" % ("/".join(parts), a, b, len(lines),
                                             "\n".join(lines[a - 1:b]))


# ================================================================ 写类

_HEAD_RX = re.compile(r"^#{1,6}[ \t]*\S.*$", re.M)   # Markdown 标题行（# 后有无空格都认）


def _dup_heads(text: str, old: str, new: str) -> list:
    """new 里引入、old 里没有、且文件里已存在的 Markdown 标题行。

    真模型实测（2026-11-24）：往 内容简介.md 中间插新节时，会把紧邻其上的那条文献的
    「## 标题」「**引用**」一并复制进 new——同一篇文献出现两节，靠条目题头配对的功能就乱了。
    内容简介、总索引这类"标题即主键"的文件必须在工具层挡住。"""
    new = str(new or "")
    if "#" not in new:
        return []
    have = set(_HEAD_RX.findall(text))
    in_old = set(_HEAD_RX.findall(str(old or "")))
    out = []
    for h in _HEAD_RX.findall(new):
        if h in have and h not in in_old and h not in out:
            out.append(h)
    return out


def write_file(rel, content) -> str:
    """新建或整体覆盖文本文件（覆盖前自动备份）。"""
    full, parts = _resolve(rel)
    _check_write(parts)
    _check_name(parts[-1])
    if Path(full).suffix.lower() not in TEXT_WRITE:
        raise ValueError("只允许写文本类文件（%s）" % "、".join(sorted(TEXT_WRITE)))
    text = str(content or "").replace("\r\n", "\n")
    if not text.strip():
        raise ValueError("内容为空（不想保留某文件请用 trash_path）")
    if len(text.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("内容超过 2MB 上限")
    if os.path.isdir(full):
        raise ValueError("同名文件夹已存在: " + "/".join(parts))
    if not os.path.isdir(os.path.dirname(full)):
        raise ValueError("上级文件夹不存在（可先用 make_dir 创建）")
    existed = os.path.exists(full)
    with _lock:
        bak = _backup(full, parts) if existed else ""
        _atomic_write(full, text)
    if existed:
        return "已覆盖 %s（%d 字符；原内容已备份到 %s）" % ("/".join(parts), len(text), bak or "备份失败")
    return "已新建 %s（%d 字符）" % ("/".join(parts), len(text))


def edit_file(rel, old, new, replace_all=False) -> str:
    """精确子串替换（old 须与原文逐字符一致；多处命中且未设 replace_all 则报错不写）。"""
    full, parts = _resolve(rel)
    _check_write(parts)
    if Path(full).suffix.lower() not in TEXT_WRITE:
        raise ValueError("只能编辑文本类文件（%s）" % "、".join(sorted(TEXT_WRITE)))
    if not os.path.isfile(full):
        raise ValueError("文件不存在: " + "/".join(parts))
    old, new = str(old or "").replace("\r\n", "\n"), str(new or "").replace("\r\n", "\n")   # 与原文同口径（LF）
    if not old:
        raise ValueError("old 不能为空")
    if len(new.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("new 超过 2MB 上限")
    text = _read_text(full).replace("\r\n", "\n")
    n = text.count(old)
    if n == 0:
        raise ValueError("未找到要替换的原文（须与文件逐字符一致，含空格与缩进——先 read_file 核对）")
    if n > 1 and not replace_all:
        raise ValueError("要替换的原文出现了 %d 处、不唯一——多带一些上下文使其唯一，或设 replace_all=true" % n)
    dups = _dup_heads(text, old, new)
    if dups:
        raise ValueError(
            "new 里重复了文件中已有的标题行「%s」，会让同一节出现两次。要在某条目**之前**插入新节："
            "让 old 从该条目的标题行「## …」开始，new = 新节全文＋原标题行及其后内容原样保留；"
            "要在**末尾**加一节：改用 append_file。" % dups[0][:60])
    with _lock:
        bak = _backup(full, parts)
        _atomic_write(full, text.replace(old, new) if replace_all else text.replace(old, new, 1))
    return "已修改 %s（替换 %d 处%s；原内容已备份到 %s）" % (
        "/".join(parts), n if replace_all else 1, "，全部" if replace_all and n > 1 else "",
        bak or "备份失败")


def append_file(rel, content) -> str:
    """在文本文件末尾追加一段（与梳理器写内容简介同一做法：空一行后接新段）。
    给 内容简介.md 加一节首选它——不用找 old，也不会把别的条目弄重。"""
    full, parts = _resolve(rel)
    _check_write(parts)
    if Path(full).suffix.lower() not in TEXT_WRITE:
        raise ValueError("只允许追加到文本类文件（%s）" % "、".join(sorted(TEXT_WRITE)))
    text = str(content or "").replace("\r\n", "\n")
    if not text.strip():
        raise ValueError("内容为空")
    if len(text.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("内容超过 2MB 上限")
    if os.path.isdir(full):
        raise ValueError("同名文件夹已存在: " + "/".join(parts))
    if not os.path.isdir(os.path.dirname(full)):
        raise ValueError("上级文件夹不存在（可先用 make_dir 创建）")
    existed = os.path.isfile(full)
    with _lock:
        old = _read_text(full).replace("\r\n", "\n") if existed else ""
        dups = _dup_heads(old, "", text)
        if dups:
            raise ValueError("要追加的内容里有一节在文件里已经存在：「%s」——同一篇文献只保留一节，"
                             "要改原有那一节请用 edit_file" % dups[0][:60])
        bak = _backup(full, parts) if existed else ""
        _atomic_write(full, (old.rstrip() + "\n\n" if old.strip() else "") + text.strip() + "\n")
    return "已%s %s 末尾追加 %d 字符%s" % (
        "在" if existed else "新建文件并写入", "/".join(parts), len(text.strip()),
        "（原内容已备份到 %s）" % bak if bak else "")


def make_dir(rel) -> str:
    """新建文件夹（含缺失的上级；已存在则报错）。"""
    full, parts = _resolve(rel)
    _check_write(parts)
    _check_name(parts[-1])
    if os.path.exists(full):
        raise ValueError("已存在同名文件或文件夹: " + "/".join(parts))
    for i in range(1, len(parts) + 1):          # 上级逐级过护栏（make_dir 会一并建出）
        _check_write(parts[:i])
        _check_name(parts[i - 1])
    Path(full).mkdir(parents=True, exist_ok=False)
    return "已新建文件夹 %s" % "/".join(parts)


def create_topic(name) -> str:
    """新建主题文件夹（文献PDF/<name>＋内容简介.md 骨架＋总索引小节）。
    主题名惯例「两位序号_名称」，序号接续现有最大号。"""
    nm = _check_name(name)
    if len(nm) > 60:
        raise ValueError("主题名过长（≤60 字符）")
    root = Path(str(config.library_root())) / TOPIC_ROOT
    if not root.is_dir():
        raise ValueError("文献PDF/ 文件夹不存在")
    d = root / nm
    if d.exists():
        raise ValueError("主题已存在: " + nm)
    d.mkdir()
    (d / BRIEF_NAME).write_text(
        "# %s 文件夹简介\n\n> **定位**：（待补）\n> **收录判据**：（待补）\n> **与相近主题分界**：（待补）\n" % nm,
        encoding="utf-8")
    return "已新建主题 文献PDF/%s（含 %s 骨架，定位与判据待补）%s" % (
        nm, BRIEF_NAME, "，并在总索引建了小节与编号表行" if _register_topic(nm) else
        "；总索引未登记成功，请用 read_file＋edit_file 手动补「### %s」小节" % nm)


def _register_topic(topic: str) -> bool:
    """总索引登记新主题：「文献清单」末尾加空小节、编号体系表加一行（尽力而为）。"""
    fp = Path(str(config.library_root())) / MASTER_INDEX
    if not fp.is_file():
        return False
    try:
        lines = _read_text(str(fp)).replace("\r\n", "\n").split("\n")
        head = "### " + topic
        if any(ln.strip() == head for ln in lines):
            return True
        if not any(ln.startswith("| 文件 | 出处 |") for ln in lines):
            return False
        _backup(str(fp), [MASTER_INDEX])
        # ① 小节：插在「文献清单」之后第一个二级标题之前；找不到则追加到末尾
        start = next((i for i, ln in enumerate(lines) if ln.startswith("## 文献清单")), -1)
        end = next((i for i in range(start + 1, len(lines)) if start >= 0 and lines[i].startswith("## ")),
                   len(lines))
        block = ["", head, "", "| 文件 | 出处 |", "|---|---|", ""]
        lines[end:end] = block
        # ② 编号体系表：在最后一个 "| NN | " 行后插一行
        m = re.match(r"^(\d+)", topic)
        row = "| %s | %s | （AI 新建，说明待补） |" % (m.group(1) if m else "—", topic)
        # 编号体系表范围：其二级标题起、下一个二级标题止——只在表内找末行，别插进别的表
        t0 = next((i for i, ln in enumerate(lines) if ln.startswith("## 主题编号体系")), -1)
        t1 = next((i for i in range(t0 + 1, len(lines)) if t0 >= 0 and lines[i].startswith("## ")), len(lines))
        last = max((i for i in range(t0 + 1, t1) if t0 >= 0 and re.match(r"^\| (\d+|—) \|", lines[i])),
                   default=-1)
        if last >= 0:
            lines.insert(last + 1, row)
        _atomic_write(str(fp), "\n".join(lines))
        return True
    except OSError:
        return False


def _move(src, dst, log=True) -> tuple:
    sfull, sparts = _resolve(src)
    dfull, dparts = _resolve(dst)
    _check_source(sparts, from_trash=True)
    _check_write(dparts)
    if not os.path.exists(sfull):
        raise ValueError("源不存在: " + _rel_of(sfull))
    if os.path.isdir(sfull) and len(sparts) == 2 and sparts[0] == TOPIC_ROOT and not (
            len(dparts) == 2 and dparts[0] == TOPIC_ROOT):
        raise ValueError("主题文件夹只能在 文献PDF/ 内改名，不能整体挪到别处")
    if os.path.isdir(dfull):                    # 目标是现成文件夹 → 移入其中、保留原名
        dparts = dparts + [os.path.basename(sfull)]
        dfull = os.path.join(dfull, os.path.basename(sfull))
    _check_write(dparts)
    _check_name(dparts[-1])
    s_abs, t_abs = os.path.abspath(sfull), os.path.abspath(dfull)
    if t_abs == s_abs or t_abs.startswith(s_abs + os.sep) or s_abs.startswith(t_abs + os.sep):
        raise ValueError("不能把文件夹移到它自己内部（或目标就是原位置）")
    if os.path.exists(dfull):
        raise ValueError("目标已存在（不覆盖）: %s——换个名字，或先把旧文件挪走" % _rel_of(dfull))
    if not os.path.isdir(os.path.dirname(dfull)):
        raise ValueError("目标上级文件夹不存在（可先用 make_dir 创建）")
    with _lock:
        shutil.move(sfull, dfull)
        if log:                 # 撤销动作本身只记一条 restore（由 undo_moves 记），不重复入账
            _log_move("move", sfull, dfull)
        _forget_inbox_pdf(sfull)
    return sfull, dfull


def move_path(src, dst) -> str:
    """移动/重命名文件或文件夹。dst 是目标完整路径；若 dst 是现成文件夹则移入其中。"""
    sfull, dfull = _move(src, dst)
    return "已移动：%s → %s（撤销：用 move_path 反向移回）" % (_rel_of(sfull), _rel_of(dfull))


def trash_path(rel) -> str:
    """移入回收站（_文献回收站/AI移入/，不永久删除；原路径记入移动日志）。"""
    sfull, sparts = _resolve(rel)
    _check_source(sparts, from_trash=False)
    if not os.path.exists(sfull):
        raise ValueError("源不存在: " + (str(rel) or "")[:200])
    base = os.path.basename(sfull)
    dest_dir = os.path.join(_lib_root(), TRASH_DIR, AI_TRASH)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    with _lock:
        Path(dest_dir).mkdir(parents=True, exist_ok=True)
        dfull = os.path.join(dest_dir, "%s_%s" % (stamp, base))
        for i in range(2, 100):                 # 同秒同名 → 加序号（时间戳_序号_原名）
            if not os.path.exists(dfull):
                break
            dfull = os.path.join(dest_dir, "%s_%d_%s" % (stamp, i, base))
        if os.path.exists(dfull):
            raise ValueError("回收站里同名项过多，请稍后再试")
        shutil.move(sfull, dfull)
        _log_move("trash", sfull, dfull)
        _forget_inbox_pdf(sfull)
    return "已移入回收站：%s → %s（没有永久删除；撤销用 move_path 把它移回原处）" % (
        _rel_of(sfull), _rel_of(dfull))


def _forget_inbox_pdf(sfull: str) -> None:
    """收件箱顶层 PDF 被移走 → 同步核销其条目，索引与磁盘保持一致。"""
    try:
        from backend.domain import inbox
        parent = os.path.dirname(os.path.abspath(sfull))
        if os.path.basename(parent) != INBOX_DIR or parent != os.path.join(_lib_root(), INBOX_DIR):
            return
        name = os.path.basename(sfull)
        for e in inbox.list_entries():
            if e.get("file") == name:
                inbox.remove(e["id"], delete_file=False)
    except Exception:
        pass


def undo_moves(n=1) -> str:
    """按移动日志撤销最近 n 次 AI 移动/回收（后进的先撤）。"""
    try:
        n = max(1, min(20, int(n or 1)))
    except (TypeError, ValueError):
        n = 1
    recs = _undoable_records()
    if not recs:
        return "没有可撤销的 AI 移动记录"
    done, failed = [], []
    for r in reversed(recs[-n:]):
        try:
            sfull, dfull = _move(r["dst"], r["src"], log=False)
            _log_move("restore", sfull, dfull)
            done.append("%s → %s" % (_rel_of(sfull), _rel_of(dfull)))
        except (ValueError, OSError) as ex:
            failed.append("%s（%s）" % (r["dst"], ex))
    if not done:
        return "撤销失败，%d 项都没能撤回：%s" % (len(failed), "；".join(failed))
    out = "已撤销 %d 项：%s" % (len(done), "；".join(done))
    if failed:
        out += "。另有 %d 项没能撤回：%s" % (len(failed), "；".join(failed))
    return out


def _undoable_records() -> list:
    """移动日志里仍可撤销的记录（时间序）。每条 restore 抵消它之前最近的一条移动/回收——
    撤销动作本身经 _move(log=False) 不再入账，否则下次会去撤一个早已不存在的文件。"""
    fp = _store_dir() / "_moves.jsonl"
    if not fp.is_file():
        return []
    recs = []
    for ln in _read_text(str(fp)).splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("kind") in ("move", "trash") and r.get("src") and r.get("dst"):
            recs.append(r)
        elif r.get("kind") == "restore" and recs:
            recs.pop()
    return recs
