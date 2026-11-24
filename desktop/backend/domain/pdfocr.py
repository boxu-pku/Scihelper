"""backend/domain/pdfocr.py — 扫描版 PDF 的 OCR 兜底（2026-11-23）。

背景：梳理管线遇无文本层 PDF 一律判"软件无法通读，请手动归类"，收件箱里的
扫描版教材/讲义永远卡住。这里用 Windows 自带的 OCR 引擎（Windows.Media.Ocr，
零新依赖：PyMuPDF 渲染页图 → Windows PowerShell 调 WinRT 识别）补出文本，
让归类、read_pdf、全文检索对扫描件同样可用。

- 只在 Windows 且系统装有 OCR 语言包时可用；其余平台/缺语言包一律返回 {}，
  调用方降级为"仅凭题录归位"，不报错。
- 语言优先中/日（其模型同时认拉丁字母与数字），都没有再用系统首选（如 en-US）。
- 中文引擎会在汉字间插空格，_clean 负责压回；识别质量足够判断"这是什么文献"，
  但个别字符会有误——调用方给 LLM 的提示里要注明。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MAX_PAGES = 40            # 单次最多识别页数（长文档由调用方挑页）
_TIMEOUT = 180

# Windows PowerShell 5.1 脚本：全脚本不含双引号（-Command 经 argv 传递时引号易被打乱），
# 输入输出都是 UTF-8 JSON；__IN__ 为输入文件路径（单引号字面量）。
_PS = r'''
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $m = $asTaskGeneric.MakeGenericMethod($type); $t = $m.Invoke($null, @($op)); $null = $t.Wait(-1); $t.Result }
$spec = Get-Content -LiteralPath '__IN__' -Raw -Encoding UTF8 | ConvertFrom-Json
$langs = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })
$pick = $null
foreach ($want in @('zh-Hans-CN', 'zh-Hant-TW', 'zh-Hant-HK', 'ja-JP', 'ko-KR', 'en-US')) { if ($langs -contains $want) { $pick = $want; break } }
if (-not $pick -and $langs.Count -gt 0) { $pick = $langs[0] }
$engine = $null
$err = ''
if ($pick) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($pick)) }
if (-not $engine) { $err = 'no ocr language pack'; $pick = $null }
$pages = New-Object System.Collections.ArrayList
if ($engine) {
    foreach ($f in $spec.files) {
        $p = Join-Path $spec.dir $f
        $item = @{ f = $f; t = ''; e = '' }
        try {
            $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
            $s = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
            $d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $b = Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $r = Await ($engine.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
            $s.Dispose()
            $lines = @($r.Lines | ForEach-Object { $_.Text })
            $item.t = $lines -join [char]10
        } catch { $item.e = $_.Exception.Message }
        [void]$pages.Add($item)
    }
}
@{ lang = $pick; error = $err; pages = $pages } | ConvertTo-Json -Compress -Depth 4
'''

_CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef"


def _clean(t: str) -> str:
    """压掉中文引擎插在汉字/全角符号之间的空格，规范余下空白。"""
    t = re.sub(r"(?<=[%s])[ \t]+(?=[%s])" % (_CJK, _CJK), "", str(t or ""))
    return re.sub(r"[ \t]+", " ", t).strip()


def supported() -> bool:
    """平台层面是否可能可用（真伪以 languages() 为准；非 Windows 直接 False）。"""
    return sys.platform == "win32"


def _run(script_in: dict, timeout: int = _TIMEOUT) -> dict:
    """把页图目录与文件名清单交给 PowerShell，返回 {lang, error, pages:[{f,t,e}]}。"""
    work = tempfile.mkdtemp(prefix="litlib-ocr-")
    try:
        in_path = Path(work) / "in.json"
        in_path.write_text(json.dumps(script_in, ensure_ascii=False), encoding="utf-8")
        script = _PS.replace("__IN__", str(in_path).replace("'", "''"))
        r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raw = r.stdout.decode("utf-8", errors="replace").strip().lstrip("\ufeff")
        doc = json.loads(raw or "{}")
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def languages() -> list:
    """系统已装的 OCR 语言（如 ['zh-Hans-CN']）；不可用返回 []。"""
    if not supported():
        return []
    d = _run({"dir": tempfile.gettempdir(), "files": []}, timeout=60)
    if not d:
        return []
    # 只装一种语言时 -Compress 把 pages 压成对象/空串，这里只用 lang/error 判断
    return [str(d.get("lang"))] if d.get("lang") else []


def ocr_pages(pdf_path, indices, *, dpi: int = 150, timeout: int = _TIMEOUT) -> dict:
    """识别 pdf_path 的指定页（0 基页号）→ {页号: 文本}；任何失败返回 {}。"""
    if not supported():
        return {}
    try:
        idx = sorted({int(i) for i in indices if int(i) >= 0})[:MAX_PAGES]
    except (TypeError, ValueError):
        return {}
    if not idx:
        return {}
    work = tempfile.mkdtemp(prefix="litlib-ocr-")
    try:
        import fitz
        files, order = [], {}
        with fitz.open(pdf_path) as doc:
            if doc.needs_pass:
                return {}
            for i in idx:
                if i >= doc.page_count:
                    continue
                pm = doc[i].get_pixmap(dpi=max(72, min(300, int(dpi))))
                name = "p%05d.png" % i
                pm.save(str(Path(work) / name))
                files.append(name)
        if not files:
            return {}
        d = _run({"dir": work, "files": files}, timeout=timeout)
        items = d.get("pages") or []
        if isinstance(items, dict):
            items = [items]
        out = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            text = _clean(it.get("t"))
            if text:
                try:
                    out[int(str(it.get("f"))[1:6])] = text
                except ValueError:
                    continue
        return out
    except Exception:
        return {}
    finally:
        shutil.rmtree(work, ignore_errors=True)
