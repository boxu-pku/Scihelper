"""AI 助手界面冒烟。使用临时库、PyMuPDF、本地假 LLM 和 Playwright，Windows 默认使用 Edge；不联网。

在 desktop 下运行 python _build/smoke_ai_chat.py [--exe dist/文献库/文献库.exe]。
验证 2026-11-24 的改动：保存并测试后模型下拉即时刷新、处理中的活动提示与停止按钮、
逐条确认卡（含"等待你确认"）、新工具卡（list_dir / wait）、后台梳理批次结束后自动出现
系统通知并自动汇报、内置任务「整理收件箱」的新提示词、完全访问模式下写工具不再弹确认卡。
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import time

import fitz
from playwright.sync_api import expect, sync_playwright

from smoke_pdf_reader import DESKTOP, request, running

# 假 LLM 的应答脚本：上一步是哪个工具 → 下一步调什么；sort_inbox 之后回复"已启动"
_STEPS = {
    "": ("read_pdf", {"rel": "_文献收件箱/扫描件.pdf", "pages": 1}, "读一下扫描件首页"),   # 顺带验 OCR
    "read_pdf": ("list_inbox", {}, "先看收件箱"),
    "list_inbox": ("list_dir", {"path": "_文献收件箱"}, "列一下收件箱目录"),
    "list_dir": ("wait", {"seconds": 6}, "等一会儿"),
    "wait": ("sort_inbox", {"depth": "light"}, "启动轻量梳理"),
    "sort_inbox": None,
}


_CALLS = []  # 假服务实际收到的路径/模型/鉴权头，验证跨厂商切换不串 Key


def _decide(messages):
    """→ (助手回复文本, 人为延迟秒数)。梳理器的归类请求按固定 JSON 应答。"""
    users = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
    if any("为下面这篇文献确定归类主题" in u for u in users):
        return json.dumps({"topic": "00_声速", "suggest_new_topic": "", "pdf_name": "测试 2020 - 样本",
                           "digest_name": "测试_2020_样本详解", "reason": "假 LLM",
                           "index_row": 'Test Author, "Sample Title", J. Test 1, 2 (2020)'},
                          ensure_ascii=False), 4.0                                  # 归类慢一点：批次要跑得住才看得见顶栏徽标
    if users and (users[-1].startswith("〔系统通知〕") or "〔系统唤醒〕" in users[-1]):   # 批次结束被唤醒
        return json.dumps({"reply": "梳理完成汇报（假）"}, ensure_ascii=False), 0.5
    last, slow = "", False
    for u in reversed(users):
        m = re.match(r"〔工具结果 (\S+?)（", u)
        if m:
            last = m.group(1)
            break
        if not u.startswith("〔"):                              # 真正的用户消息
            slow = u.startswith("慢")
            break
    if slow:                                                   # 故意慢：在途的模型请求打断不了，停止要等它返回
        return json.dumps({"reply": "慢慢想完了"}, ensure_ascii=False), 8
    step = _STEPS.get(last, _STEPS[""])
    if step is None:
        return json.dumps({"reply": "已启动，完成后自动汇报"}, ensure_ascii=False), 0.5
    name, args, say = step
    return json.dumps({"tool": name, "args": args, "say": say}, ensure_ascii=False), 1.5


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):                                           # /v1、/v2、/v3 的 models
        models = (["deepseek-flash", "deepseek-v4-pro"] if self.path.startswith("/v2/") else
                  ["glm-5.3-flash", "glm-5.3"] if self.path.startswith("/v3/") else ["fake-model"])
        self._send(json.dumps({"data": [{"id": m} for m in models]}).encode())

    def do_POST(self):                                          # /v1、/v2、/v3 的 chat/completions
        n = int(self.headers.get("Content-Length") or 0)
        doc = json.loads(self.rfile.read(n) or b"{}")
        _CALLS.append({"path": self.path, "model": doc.get("model"),
                       "authorization": self.headers.get("Authorization")})
        content, delay = _decide(doc.get("messages") or [])
        time.sleep(delay)
        self._send(json.dumps({
            "id": "fake", "object": "chat.completion", "model": "fake-model",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}},
            ensure_ascii=False).encode("utf-8"))


def start_fake_llm() -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def make_sample_pdf(path: Path, tag: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as pdf:
        for _ in range(3):
            pdf.new_page().insert_textbox(fitz.Rect(50, 60, 545, 780),
                                          "Sample paper %s on sound velocity of shocked quartz. " % tag * 12,
                                          fontsize=12)
        pdf.save(str(path))


def make_scan_pdf(path: Path, source: Path):
    """把一个文本 PDF 的首页渲染成图再装回新 PDF——没有文本层的扫描件（逼出 OCR）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open(str(source)) as src:
        png = src[0].get_pixmap(dpi=150).tobytes("png")
    with fitz.open() as pdf:
        pdf.new_page().insert_image(fitz.Rect(0, 0, 595, 842), stream=png)
        pdf.save(str(path))


def make_library(root: Path, llm_port: int):
    lib = root / "库"
    for t in ("00_声速", "01_冲击波方法"):
        d = lib / "文献PDF" / t
        d.mkdir(parents=True)
        (d / "内容简介.md").write_text(
            "# %s 文件夹简介\n\n> **定位**：测试主题。\n> **收录判据**：略。\n" % t, encoding="utf-8")
    (lib / "我的笔记").mkdir()
    (lib / "已下载文献总索引.md").write_text(
        "# 已下载文献总索引\n\n## 主题编号体系\n\n| 编号 | 主题 | 典型内容 |\n|---|---|---|\n"
        "| 00 | 00_声速 | 略 |\n\n## 文献清单\n\n### 00_声速\n\n| 文件 | 出处 |\n|---|---|\n\n## 更新日志\n",
        encoding="utf-8")
    make_sample_pdf(lib / "_文献收件箱" / "样本甲.pdf", "甲")
    make_scan_pdf(lib / "_文献收件箱" / "扫描件.pdf", lib / "_文献收件箱" / "样本甲.pdf")
    (root / "config.toml").write_text(
        '[paths]\nlibrary_root = %s\n[ai]\nbase_url = "http://127.0.0.1:%d/v1"\napi_key = "fake"\n'
        'model = "fake-model"\nallow_local = true\n' % (json.dumps(str(lib), ensure_ascii=False), llm_port),
        encoding="utf-8")
    return lib


def _run_flow(page, base, drawer, *, approval: bool):
    """跑一遍「整理收件箱」流程：read_pdf(扫描件) → list_inbox → list_dir → wait → sort_inbox → 系统通知 → 汇报。
    wait 开始后把抽屉关掉，全程只看顶栏按钮徽标（用户报"看不到后台进行的情况"）。"""
    cards = drawer.locator(".aic-tool")
    btn = page.locator(".menubar button.mb-ai")
    expect(cards.filter(has_text="read_pdf").first).to_be_visible(timeout=30000)
    read = next(m for m in request(base + "/api/ai/chat")["messages"]
                if m.get("role") == "tool" and m.get("name") == "read_pdf")
    assert read["ok"], read.get("result")                            # 打包版里 OCR 也要真能用
    assert "OCR" in read["result"] and "sample" in read["result"].lower(), read["result"][:300]
    expect(cards.filter(has_text="list_inbox").first).to_be_visible(timeout=20000)
    expect(cards.filter(has_text="list_dir").first).to_be_visible(timeout=20000)

    # ① 关掉抽屉：AI 还在干活（正在 wait）→ 顶栏有 ⏳，悬停说明它在做什么
    btn.click()
    expect(drawer).to_be_hidden()
    busy, sort_badge, unread = (btn.locator('[data-ai="busy"]'), btn.locator('[data-ai="sort"]'),
                                btn.locator('[data-ai="unread"]'))
    expect(busy).to_be_visible(timeout=15000)
    expect(btn).to_have_attribute("title", re.compile(r"AI 正在处理：等待中"))

    if approval:
        # ② 逐条确认：写操作等着你批准 → 顶栏提示"等你确认"（否则关了抽屉就没人知道它卡在这）
        expect(btn).to_have_attribute("title", re.compile("等你确认"), timeout=30000)
        expect(busy).to_be_visible()
        btn.click()                                                # 打开抽屉去批准
        expect(drawer.locator(".aic-pend")).to_be_visible()
        expect(drawer.locator(".aic-busy")).to_contain_text("等待你确认：sort_inbox")
        drawer.locator(".ok-btn").click()
        expect(drawer.locator(".aic-pend")).to_have_count(0)
        btn.click()                                                # 批准后立刻再关上，看后台批次
        expect(drawer).to_be_hidden()
    # ③ 后台批次进行中：顶栏 ⏳ 已完成/总数，悬停给出当前阶段；抽屉关着也看得见
    expect(sort_badge).to_be_visible(timeout=30000)
    expect(sort_badge).to_have_text(re.compile(r"⏳ \d/2"))
    expect(btn).to_have_attribute("title", re.compile(r"AI 梳理批次在后台进行：已完成 \d/2（当前：.+）"))
    assert batch_running(base)                                     # 刚才看到的确实是"在跑"，不是残留
    # ④ 批次结束、AI 被唤醒汇报——抽屉一直关着：⏳ 消失，出现 💬 新汇报提示
    expect(sort_badge).to_have_count(0, timeout=60000)
    expect(busy).to_have_count(0, timeout=60000)
    expect(unread).to_be_visible(timeout=60000)
    expect(btn).to_have_attribute("title", re.compile("AI 有新汇报"))
    order = request(base + "/api/ai/chat")["messages"]
    # 两种时序都正确：批次在 AI 说"已启动"之后才结束 → 已启动 → 通知 → 唤醒汇报；
    # 批次在 AI 收到 sort_inbox 结果之前就结束 → 过时的"已启动"被丢弃，直接汇报。
    note_at = next(i for i, m in enumerate(order) if m.get("note"))
    report_at = next(i for i, m in enumerate(order)
                     if m.get("role") == "assistant" and m.get("content") == "梳理完成汇报（假）")
    assert note_at < report_at
    # ⑤ 点开抽屉：新汇报提示清掉，汇报与系统通知都在
    btn.click()
    expect(drawer).to_be_visible()
    expect(unread).to_have_count(0)
    expect(drawer.locator(".aic-ai").filter(has_text="梳理完成汇报（假）")).to_be_visible()
    expect(drawer.locator(".aic-busy")).to_have_count(0)          # 回合结束，提示条收起
    expect(drawer.locator("textarea")).to_be_enabled()
    names = cards.locator("b").all_inner_texts()
    assert names[:5] == ["read_pdf", "list_inbox", "list_dir", "wait", "sort_inbox"], names


def batch_running(base) -> bool:
    """后台梳理批次是否还在跑。"""
    return bool(request(base + "/api/ai/activity")["sort"]["running"])


def verify(page, base, lib: Path):
    page.goto(base)
    page.locator(".menubar button.mb-ai").click()
    drawer = page.locator(".aic")
    expect(drawer).to_be_visible()
    box, busy = drawer.locator("textarea"), drawer.locator(".aic-busy")

    # ① 旧配置迁移后依次保存 DeepSeek 与 GLM：分组共存，来回切换不串地址/Key
    model_select = drawer.locator(".ctrl-sel")

    def option(vendor, name):
        return model_select.locator(f'optgroup[label="{vendor}"] option').filter(has_text=name).first

    def choose(vendor, name):
        value = option(vendor, name).get_attribute("value")
        model_select.select_option(value=value)
        expect(model_select).to_have_value(value)

    expect(option("自定义", "fake-model")).to_have_count(1)
    drawer.locator('button[title^="AI 设置"]').click()
    settings = drawer.locator(".ai")
    settings.get_by_role("button", name="DeepSeek", exact=True).click()
    current_url = request(base + "/api/ai/config")["cfg"]["base_url"]
    deepseek_url = current_url.replace("/v1", "/v2")
    settings.get_by_label("Base URL", exact=True).fill(deepseek_url)
    settings.locator(".ai-check input").check()
    settings.locator(".ai-key input").fill("fake-deepseek")
    settings.get_by_label("模型", exact=True).fill("deepseek-flash")
    settings.get_by_role("button", name="保存并测试", exact=True).click()
    expect(settings.locator(".ai-test")).to_contain_text("连接成功", timeout=15000)
    expect(option("DeepSeek", "deepseek-flash")).to_have_count(1)
    expect(option("DeepSeek", "deepseek-v4-pro")).to_have_count(1)
    expect(option("自定义", "fake-model")).to_have_count(1)       # 新厂商不能覆盖迁移配置
    expect(model_select).to_have_value(option("DeepSeek", "deepseek-flash").get_attribute("value"))

    settings.get_by_role("button", name="智谱 GLM·Coding 订阅", exact=True).click()
    zhipu_url = current_url.replace("/v1", "/v3")
    settings.get_by_label("Base URL", exact=True).fill(zhipu_url)
    settings.locator(".ai-check input").check()
    settings.locator(".ai-key input").fill("fake-zhipu")
    settings.get_by_label("模型", exact=True).fill("glm-5.3-flash")
    settings.get_by_role("button", name="保存并测试", exact=True).click()
    expect(settings.locator(".ai-test")).to_contain_text("连接成功", timeout=15000)
    expect(option("智谱 GLM", "glm-5.3-flash")).to_have_count(1)
    expect(option("智谱 GLM", "glm-5.3")).to_have_count(1)
    expect(option("DeepSeek", "deepseek-v4-pro")).to_have_count(1)  # GLM 保存后 DeepSeek 仍在
    expect(option("自定义", "fake-model")).to_have_count(1)

    # 设置弹窗按 profile 恢复各自地址、模型目录与“Key 已保存”状态
    settings.get_by_role("button", name=re.compile("DeepSeek")).click()
    expect(settings.get_by_label("Base URL", exact=True)).to_have_value(deepseek_url)
    expect(settings.get_by_label("模型", exact=True)).to_have_value("deepseek-flash")
    expect(settings.locator(".ai-key input")).to_have_attribute("placeholder", re.compile("已保存"))
    settings.get_by_role("button", name=re.compile("智谱 GLM·Coding")).click()
    expect(settings.get_by_label("Base URL", exact=True)).to_have_value(zhipu_url)
    expect(settings.locator(".ai-key input")).to_have_attribute("placeholder", re.compile("已保存"))
    settings.locator(".ai-head button").click()

    choose("DeepSeek", "deepseek-v4-pro")
    cfg = request(base + "/api/ai/config")["cfg"]
    assert cfg["base_url"] == deepseek_url and cfg["model"] == "deepseek-v4-pro"
    request(base + "/api/ai/test", {})
    assert _CALLS[-1] == {"path": "/v2/chat/completions", "model": "deepseek-v4-pro",
                          "authorization": "Bearer fake-deepseek"}
    choose("智谱 GLM", "glm-5.3-flash")
    cfg = request(base + "/api/ai/config")["cfg"]
    assert cfg["base_url"] == zhipu_url and cfg["model"] == "glm-5.3-flash"
    assert any(p["id"] == "deepseek" and p["api_key"] for p in cfg["profiles"])
    request(base + "/api/ai/test", {})
    assert _CALLS[-1] == {"path": "/v3/chat/completions", "model": "glm-5.3-flash",
                          "authorization": "Bearer fake-zhipu"}
    choose("DeepSeek", "deepseek-flash")

    # 页面重载后全部目录和当前选择仍持久保存
    page.reload(wait_until="domcontentloaded")
    page.locator(".menubar button.mb-ai").click()
    expect(option("DeepSeek", "deepseek-v4-pro")).to_have_count(1)
    expect(option("智谱 GLM", "glm-5.3-flash")).to_have_count(1)
    expect(model_select).to_have_value(option("DeepSeek", "deepseek-flash").get_attribute("value"))

    # ② 处理中的活动提示与停止按钮
    box.fill("慢慢想一下")
    box.press("Enter")
    expect(busy).to_contain_text("思考中")
    expect(drawer.locator(".stop-btn")).to_be_visible()
    send_btn = drawer.locator(".send-btn")
    expect(send_btn.locator(".send-spinner")).to_be_visible()   # 右下角发送处转圈，明确正在工作
    expect(send_btn).to_contain_text("处理中")
    expect(send_btn).to_have_attribute("title", re.compile("AI .*思考中"))
    expect(box).to_be_disabled()
    expect(model_select).to_be_disabled()                       # 回合中禁止换厂商/凭据
    drawer.locator(".stop-btn").click()
    expect(busy).to_contain_text("正在停止")                    # 在途请求返回前的中间态
    expect(drawer.locator(".aic-ai").filter(has_text="已按你的要求停止")).to_be_visible(timeout=25000)
    assert not drawer.locator(".aic-ai").filter(has_text="慢慢想完了").count()   # 停止后不再采纳这次回复
    expect(busy).to_have_count(0)
    expect(send_btn.locator(".send-spinner")).to_have_count(0)
    expect(send_btn).to_have_text("发送")
    expect(box).to_be_enabled()
    expect(model_select).to_be_enabled()

    # ③ 内置任务的新提示词 + 逐条确认模式下的完整流程
    macro = drawer.locator(".side-task").filter(has_text="整理收件箱")
    expect(macro).to_have_attribute("title", re.compile("自动叫你汇报"))
    macro.click()
    _run_flow(page, base, drawer, approval=True)
    assert not any(p.name.endswith(".pdf") for p in (lib / "_文献收件箱").iterdir())
    assert sum(p.name.startswith("测试 2020 - 样本") for p in (lib / "文献PDF" / "00_声速").iterdir()) == 2   # 文本件＋扫描件都归位

    # ④ 完全访问：新会话里再跑一遍，写工具不再弹确认卡
    make_sample_pdf(lib / "_文献收件箱" / "样本乙.pdf", "乙")
    make_scan_pdf(lib / "_文献收件箱" / "扫描件.pdf", lib / "_文献收件箱" / "样本乙.pdf")
    drawer.locator('.side-act[title="新建会话"]').click()
    expect(drawer.locator(".aic-tool")).to_have_count(0)
    toggle = drawer.locator(".ctrl-btn")
    assert "逐条确认" in toggle.inner_text()
    toggle.click()
    expect(toggle).to_have_text(re.compile("完全访问"))
    assert request(base + "/api/ai/chat")["full_access"] is True
    box.fill("再整理一遍")
    box.press("Enter")
    _run_flow(page, base, drawer, approval=False)
    assert request(base + "/api/ai/chat")["full_access"] is True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    args = parser.parse_args()
    command = [str(args.exe.resolve())] if args.exe else [sys.executable, str(DESKTOP / "launcher.py")]
    server, llm_port = start_fake_llm()
    with tempfile.TemporaryDirectory(prefix="keyantong-aichat-") as temp:
        root = Path(temp)
        lib = make_library(root, llm_port)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge" if sys.platform == "win32" else None)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            with running(command, root) as base:
                snap = request(base + "/api/ai/chat")              # 版本特征字段：确认跑的是新后端，不是旧进程
                assert "activity" in snap and any(
                    "自动叫你汇报" in (m.get("prompt") or "") for m in snap["macros"]), "后端还是旧代码"
                verify(page, base, lib)
                browser.close()
            assert not errors, errors
    server.shutdown()
    print("AI 助手界面冒烟通过：多厂商分组与独立 Key、活动提示、停止、确认卡、扫描件 OCR、批次结束自动汇报、完全访问")
