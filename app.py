# -*- coding: utf-8 -*-
"""app.py — 文献库浏览器本地服务器（仅标准库，无第三方依赖）。

用法：双击 启动文献库浏览器.bat（或 python app.py）。
行为：占用 8765–8780 中第一个空闲端口 → 自动打开默认浏览器；
      若本应用已在运行则直接打开浏览器后退出。关闭本控制台窗口即停止服务。
"""
import json
import glob
import os
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scanner  # noqa: E402
import data  # noqa: E402
import journal  # noqa: E402
import refs  # noqa: E402  2026-10-24 P1：结构化题录底座
import export  # noqa: E402  2026-10-24 P2：引用导出
import pdftext  # noqa: E402  2026-10-24 P4：PDF 全文缓存检索
import intake  # noqa: E402  2026-10-24 P5a：拖拽入库
import citedoi  # noqa: E402  2026-11-04：DOI 精确引用图

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
PORT_RANGE = range(8765, 8781)


def _is_our_server(port):
    """探测端口上是否已是本应用（用于双击二次启动时直接复用）。"""
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


_WPS_CACHE = []


def find_wps():
    """定位 WPS Office 文字主程序 wps.exe（多版本目录取最高版本号）。"""
    if _WPS_CACHE:
        return _WPS_CACHE[0]
    candidates = []
    bases = [
        r"C:\Program Files\WPS Office",
        r"C:\Program Files (x86)\WPS Office",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Kingsoft", "WPS Office"),
    ]
    for base in bases:
        if base and os.path.isdir(base):
            candidates += glob.glob(os.path.join(base, "*", "office6", "wps.exe"))
    if not candidates:
        import shutil
        w = shutil.which("wps")
        if w:
            candidates.append(w)
    if not candidates:
        return None
    candidates.sort()
    _WPS_CACHE.append(candidates[-1])
    return _WPS_CACHE[0]


def open_with_wps(full_path):
    """用 WPS 打开文件，返回 (ok, error)。"""
    wps = find_wps()
    if not wps:
        return False, "未找到 WPS Office（wps.exe），请确认安装"
    try:
        subprocess.Popen(
            [wps, full_path], close_fds=True,
            cwd=os.path.dirname(wps),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) |
                         getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        return True, ""
    except OSError as e:
        return False, str(e)


class Server(ThreadingHTTPServer):
    """禁止端口复用：Windows 上 SO_REUSEADDR 会允许多实例绑定同一端口，
    导致请求被旧实例接走；关闭后第二个实例绑定失败，走 /api/ping 探测复用逻辑。"""
    allow_reuse_address = False
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "LitBrowser/1.0"

    # ------------------------------------------------ 基础工具
    def log_message(self, fmt, *args):  # 静默常规访问日志
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if not (extra and "Cache-Control" in extra):
            self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _safe_realpath(self, rel):
        """把相对路径限制在库根目录内，防目录穿越。"""
        rel = urllib.parse.unquote(rel).replace("\\", "/")
        full = os.path.realpath(os.path.join(scanner.LIB_ROOT, rel))
        root = os.path.realpath(scanner.LIB_ROOT)
        if not (full == root or full.startswith(root + os.sep)):
            return None
        return full

    def _safe_any_path(self, rel):
        """绝对或相对路径：先按库内规则，再按知识库目录白名单（2026-08-27 issue 17:00）。"""
        full = self._safe_realpath(rel)
        if full:
            return full
        rel = urllib.parse.unquote(rel).replace("\\", "/")
        cand = os.path.realpath(rel if os.path.isabs(rel) else os.path.join(scanner.LIB_ROOT, rel))
        for d in data.list_knowledge_dirs():
            d = os.path.realpath(d)
            if cand == d or cand.startswith(d + os.sep):
                return cand
        return None

    # ------------------------------------------------ 路由
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        route, query = parsed.path, urllib.parse.parse_qs(parsed.query)

        if route == "/api/ping":
            return self._json({"ok": True})
        if route == "/open":
            """用本机 WPS 打开文件（PDF 等）。"""
            rel = (query.get("path") or [""])[0]
            full = self._safe_realpath(rel)
            if not full or not os.path.isfile(full):
                return self._json({"ok": False, "error": "文件不存在或越界"}, 404)
            ok, err = open_with_wps(full)
            return self._json({"ok": ok, "error": err}, 200 if ok else 500)
        if route == "/api/data":
            """审计 C1 修复：userdata 缓存对象被并入 scan 后，json 序列化期间可能被
            并发写线程（/api/pool 等）变更 → RuntimeError。在 refs→data 锁序内
            （与 _pool_seed 嵌套方向一致）完成 dumps，杜绝竞态。
            2026-10-24 O3 瘦身：池明细走 /api/pool 懒加载（本接口只留 pool_pending）；
            intro 截 260 字（卡片只用前 200）、related 前端零使用不再下发。"""
            scan = refs.merge_into_scan(data.merge_into_scan(scanner.scan_library()))
            scan.pop("pool", None)
            for t in scan["topics"]:
                for p in t["papers"]:
                    p.pop("related", None)
                    iv = p.get("intro") or ""
                    if len(iv) > 260:
                        p["intro"] = iv[:260] + "…（详见内容简介）"
            with refs._lock, data._lock:
                body = json.dumps(scan, ensure_ascii=False)
            return self._send(200, body, "application/json; charset=utf-8")
        if route == "/api/pool":
            """池明细懒加载端点（O3）：vPool 页按需拉取，含 theme/imp 装饰。
            验收 #2：池条目为 data 缓存共享对象，dumps 须在 data 锁内（同 /api/data 的 C1 防护）。"""
            scan = data.merge_into_scan(scanner.scan_library())
            with data._lock:
                body = json.dumps({"pool": scan.get("pool", []),
                                   "pool_pending": scan.get("pool_pending", 0)},
                                  ensure_ascii=False)
            return self._send(200, body, "application/json; charset=utf-8")
        if route == "/api/study":
            """学习资料文件夹清单（2026-10-24 根目录归集件，其他文档页展示）。"""
            return self._json(scanner.scan_study_materials())
        if route == "/api/refs":
            """结构化题录（2026-10-24 P1）：全量记录 + 完整度统计 + 补全进度。
            库为空时先跑一次离线构建（引用行解析+池反哺，<1s）。"""
            if not refs.load()["files"]:
                refs.build_offline()
            doc = refs.snapshot()   # 验收 M4：锁内深拷贝，避免与补全线程竞争
            return self._json({"files": doc["files"], "stats": refs.stats()})
        if route == "/api/refs/progress":
            """轻量补全进度（验收 m5：轮询不再触发全库扫描）。"""
            return self._json(refs.enrich_status())
        if route == "/api/export":
            """批量导出（2026-10-24 P2）：format=bib|ris|json；范围参数
            topics（csv）/minstars/status/tag/queue/verified/all；name=输出文件名。
            返回 {count, skipped, content, file} 并落盘 导出\\。"""
            try:
                return self._json(self._do_export(query))
            except (ValueError, OSError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        if route == "/api/export/list":
            """导出目录清单（前端导出页回显已生成文件）。"""
            out = []
            if os.path.isdir(export.EXPORT_DIR):
                for f in sorted(os.listdir(export.EXPORT_DIR), reverse=True):
                    fp = os.path.join(export.EXPORT_DIR, f)
                    if os.path.isfile(fp):
                        st = os.stat(fp)
                        out.append({"file": f, "size": st.st_size,
                                    "mtime": data.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
            return self._json({"files": out[:60]})
        if route == "/api/cites":
            """引用建议边 + DOI 精确引用边（2026-09-29 移出 /api/data：全量计算 ~1.5s 拖慢启动）。
            建议边带详解 mtime 签名缓存；DOI 边增量抽取缓存（citedoi.py，首次 ~0.4s）。
            DOI 已实测的对子从建议边剔除（事实优先，不再需要用户确认）。"""
            doi_edges = citedoi.edges()
            doi_pairs = {(e["src"], e["dst"]) for e in doi_edges}
            suggest = [e for e in data.filter_cite_suggest(
                scanner.citation_suggestions_cached())
                if (e["src"], e["dst"]) not in doi_pairs]
            return self._json({"citation_suggest": suggest, "citation_doi": doi_edges})
        if route == "/api/note":
            fn = os.path.basename((query.get("file") or [""])[0])
            if not fn:
                return self._json({"error": "缺少 file 参数"}, 400)
            return self._json({"file": fn, "text": data.read_note(fn)})
        if route == "/api/search":
            q = (query.get("q") or [""])[0]
            res = scanner.search(q)
            out = {"query": q, "results": res}
            if (query.get("pdf") or [""])[0] == "1":
                pdf_hits, uncached = pdftext.search(q)
                out["pdf_results"] = pdf_hits
                out["pdf_uncached"] = uncached
            return self._json(out)
        if route == "/api/pdftext/status":
            """PDF 全文索引状态（2026-10-24 P4）。"""
            st = pdftext.status()
            st.update(pdftext.cache_stats())
            return self._json(st)
        if route == "/api/refs/missing":
            """题录缺口清单（P4 完整度仪表）：缺 DOI / 缺题名 / 缺年份。"""
            return self._json(refs.missing_list())
        if route == "/api/refs/dupes":
            """重复条目检测（P4）：同 DOI 或题名归一化相同（仅报告，不自动删）。"""
            return self._json(refs.dupes_list())
        if route == "/api/md":
            rel = (query.get("path") or [""])[0]
            full = self._safe_any_path(rel)
            if not full or not os.path.isfile(full):
                return self._json({"error": "文件不存在或越界"}, 404)
            try:
                text = open(full, "r", encoding="utf-8", errors="ignore").read()
            except OSError as e:
                return self._json({"error": str(e)}, 500)
            return self._json({"path": rel, "text": text})
        if route == "/api/knowledge":
            # 知识库目录树（issue ts 17:00）：每个目录递归列 md/图片
            out = []
            for d in data.list_knowledge_dirs():
                group = {"dir": d, "files": []}
                for root, dirs, names in os.walk(d):
                    dirs[:] = sorted(x for x in dirs if not x.startswith("."))
                    for n in sorted(names):
                        if n.lower().endswith((".md", ".png", ".jpg", ".svg", ".gif")):
                            fp = os.path.join(root, n)
                            group["files"].append({
                                "name": n,
                                "path": fp.replace("\\", "/"),
                                "rel": os.path.relpath(fp, d).replace("\\", "/"),
                                **{"mtime": data.datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M")},
                            })
                out.append(group)
            return self._json({"dirs": out})

        if route == "/api/journal":
            """探索笔记（2026-09-29 设计定稿）：主题列表。"""
            return self._json(journal.list_topics())
        if route == "/api/journal/file":
            fn = os.path.basename((query.get("name") or [""])[0])
            text = journal.read_topic(fn)
            if text is None:
                return self._json({"error": "主题不存在"}, 404)
            return self._json({"name": fn, "text": text, "mtime": journal.topic_mtime(fn)})
        if route == "/api/journal/search":
            q = (query.get("q") or [""])[0]
            return self._json({"query": q, "results": journal.search(q)})
        if route == "/jimg/":
            """任意本地路径图片代理（设计决策 #3）：仅图片扩展名白名单 + 只读 + 必须已存在。"""
            full, mime = journal.image_info((query.get("path") or [""])[0])
            if full is None:
                return self._send(404 if mime else 403,
                                  "图片不存在" if mime else "仅支持图片文件",
                                  "text/plain; charset=utf-8")
            try:
                with open(full, "rb") as f:
                    body = f.read()
            except OSError:
                return self._send(404, "读取失败", "text/plain; charset=utf-8")
            return self._send(200, body, mime)

        if route in ("/", "/index.html"):
            return self._file(os.path.join(STATIC_DIR, "index.html"))
        if route.startswith("/static/"):
            full = os.path.realpath(os.path.join(STATIC_DIR, route[len("/static/"):]))
            if not full.startswith(os.path.realpath(STATIC_DIR) + os.sep) or not os.path.isfile(full):
                return self._send(404, "not found", "text/plain")
            # 审计 O1：静态资源 ETag 协商缓存——内容未变时 304，刷新省 ~2.3MB
            try:
                st = os.stat(full)
                etag = '"%x-%x"' % (st.st_mtime_ns, st.st_size)
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return None
                return self._file(full, extra={"ETag": etag,
                                               "Cache-Control": "must-revalidate"})
            except OSError:
                return self._send(404, "读取失败", "text/plain")
        if route.startswith("/file/"):
            full = self._safe_any_path(urllib.parse.unquote(route[len("/file/"):]))
            if not full or not os.path.isfile(full):
                return self._send(404, "文件不存在", "text/plain; charset=utf-8")
            return self._file(full, download="inline")

        return self._send(404, "未知路径", "text/plain; charset=utf-8")

    # ------------------------------------------------ 写接口（本机单用户）
    def do_POST(self):
        route = urllib.parse.urlparse(self.path).path
        writer = {
            "/api/meta": self._post_meta,
            "/api/note": self._post_note,
            "/api/quicknote": self._post_quicknote,
            "/api/wishlist": self._post_wishlist,
            "/api/pool": self._post_pool,
            "/api/readlog": self._post_readlog,
            "/api/author": self._post_author,   # 2026-08-27 issue 17:23 关注学者
            "/api/cite": self._post_cite,       # 2026-08-27 issue 17:27 引用边确认/忽略
            "/api/kdir": self._post_kdir,       # 2026-08-27 issue 17:00 知识库目录
            "/api/journal/append": self._post_journal_append,   # 2026-09-29 探索笔记追加条目
            "/api/journal/create": self._post_journal_create,   # 2026-09-29 探索笔记新建主题
            "/api/journal/save": self._post_journal_save,       # 第二批：全文写回（乐观锁）
            "/api/journal/rename": self._post_journal_rename,   # 第二批：改显示名
            "/api/journal/delete": self._post_journal_delete,   # 第二批：删除入回收站
            "/api/journal/paste-image": self._post_journal_paste_image,  # 第二批：截图落盘附件夹
            "/api/refs": self._post_refs,            # 2026-10-24 P1：题录手工编辑
            "/api/refs/build": self._post_refs_build,    # P1：离线全量构建/重建
            "/api/refs/enrich": self._post_refs_enrich,  # P1：后台补全（PDF+Crossref）
            "/api/export/save": self._post_export_save,  # P2：前端渲染的参考文献表回写
            "/api/pdftext/build": self._post_pdftext_build,  # P4：后台构建 PDF 全文缓存
            "/api/intake": self._post_intake,    # P5a：拖拽入库
            "/api/rename": self._post_rename,    # P5b：改名迁移
        }.get(route)
        if not writer:
            return self._json({"ok": False, "error": "未知路径"}, 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:  # 容错：个别客户端按 GBK 发送
                text = raw.decode("gbk", errors="replace")
            body = json.loads(text or "{}")
            out = writer(body)
            # 2026-09-29 第二批：写接口可返回 dict（如 save 的冲突详情/落盘路径），否则统一 ok
            return self._json(out if isinstance(out, dict) else {"ok": True})
        except (ValueError, OSError) as e:
            return self._json({"ok": False, "error": str(e)}, 500)

    @staticmethod
    def _post_meta(body):
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        data.update_paper(fn, body.get("patch") or {})

    @staticmethod
    def _post_note(body):
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        data.save_note(fn, body.get("text") or "")

    @staticmethod
    def _post_quicknote(body):
        if body.get("remove"):
            data.remove_quick_note(body["remove"])
        elif body.get("resolve"):
            data.resolve_quick_note(body["resolve"], body.get("resolution") or "")
        elif body.get("answer"):   # 2026-09-05 issue 11:12：问题面板作答
            data.answer_quick_note(body["answer"], body.get("text") or "")
        elif body.get("followup"):  # 2026-09-08 issue 10:26：问题面板对指定问题追问
            data.add_follow_up(body["followup"], body.get("text") or "")
        else:
            text = str(body.get("text") or "").strip()
            if text:
                data.add_quick_note(text, body.get("kind") or "note")

    @staticmethod
    def _post_wishlist(body):
        if body.get("remove"):
            data.remove_wishlist(body["remove"])
        else:
            text = str(body.get("text") or "").strip()
            if text:
                data.add_wishlist(text)

    @staticmethod
    def _post_pool(body):
        """文献池写接口：{id,relevance} 评相关度；{purge_low:true} 清空低相关；{add:[…]} 登记。"""
        if body.get("purge_low"):
            data.purge_low_relevance()
            return
        if isinstance(body.get("add"), list):
            data.add_pool_entries(body["add"])
            return
        pid = str(body.get("id") or "")
        if not pid:
            raise ValueError("缺少 id 参数")
        data.update_pool_entry(pid, body)

    @staticmethod
    def _post_readlog(body):
        """标记读完：{file,title?,topic?} → 移出队列并写入阅读记录。"""
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        data.complete_reading(fn, body.get("title") or "", body.get("topic") or "")

    @staticmethod
    def _post_author(body):
        """关注/取关学者：{name, follow:true|false}（2026-08-27 issue 17:23）。"""
        name = str(body.get("name") or "").strip()
        if not name:
            raise ValueError("缺少 name 参数")
        data.follow_author(name, bool(body.get("follow", True)))

    @staticmethod
    def _post_cite(body):
        """引用边：{src,dst,on} 确认/撤销；{src,dst,ignore:true} 忽略建议（issue 17:27）。"""
        src = os.path.basename(str(body.get("src") or ""))
        dst = os.path.basename(str(body.get("dst") or ""))
        if not src or not dst:
            raise ValueError("缺少 src/dst 参数")
        if body.get("ignore"):
            data.ignore_citation(src, dst)
        else:
            data.toggle_citation(src, dst, bool(body.get("on", True)))

    @staticmethod
    def _post_kdir(body):
        """知识库目录增删：{path, remove:true|false}（2026-08-27 issue 17:00）。"""
        if body.get("remove"):
            data.remove_knowledge_dir(str(body.get("path") or ""))
        else:
            data.add_knowledge_dir(str(body.get("path") or ""))

    @staticmethod
    def _post_journal_append(body):
        """探索笔记追加条目：{topic 或 file, title, body, source: ai|human}；按主题名自动建或按文件追加。"""
        journal.append_entry(str(body.get("topic") or ""), body.get("title"),
                             body.get("body"), str(body.get("source") or "ai"),
                             fn=str(body.get("file") or "") or None)

    @staticmethod
    def _post_journal_create(body):
        """探索笔记新建主题：{topic}（幂等）。"""
        journal.create_topic(str(body.get("topic") or ""))

    @staticmethod
    def _post_journal_save(body):
        """探索笔记全文写回（分屏编辑自动保存）：{name, text, base_mtime?, force?}。

        返回 dict：正常 {ok, mtime}；冲突 {ok:false, conflict:true, mtime, text}
        由前端选择「加载新版本」或「覆盖保存（force）」。
        """
        return journal.save_topic(str(body.get("name") or ""), body.get("text"),
                                  body.get("base_mtime"), bool(body.get("force")))

    @staticmethod
    def _post_journal_rename(body):
        """探索笔记改显示名：{name, title}（只改首行 # 标题，不动文件名）。"""
        return journal.rename_title(str(body.get("name") or ""), body.get("title"))

    @staticmethod
    def _post_journal_delete(body):
        """探索笔记删除：{name} → 移入 探索笔记/回收站/<今日>/，附件随迁。"""
        return journal.delete_topic(str(body.get("name") or ""))

    @staticmethod
    def _post_journal_paste_image(body):
        """探索笔记粘贴截图落盘：{name, dataURL} → 附件/<主题>/时间戳.png，返回相对路径。"""
        return journal.save_paste_image(str(body.get("name") or ""), body.get("dataURL"))

    @staticmethod
    def _do_export(query):
        """P2 导出核心：范围筛选 → 写出器 → 落盘 导出\\。"""
        fmt = (query.get("format") or ["bib"])[0]
        files_f = [f for f in (query.get("files") or [""])[0].split("::") if f]
        topics_f = set(t for t in (query.get("topics") or [""])[0].split(",") if t)
        try:
            minstars = int((query.get("minstars") or [""])[0] or 0)
        except ValueError:
            minstars = 0
        status_f = (query.get("status") or [""])[0]
        tag_f = (query.get("tag") or [""])[0]
        queue_f = (query.get("queue") or [""])[0] == "1"
        verified_f = (query.get("verified") or [""])[0] == "1"
        has_filter = (topics_f or minstars or status_f or tag_f or queue_f or verified_f)
        if files_f:
            has_filter = True   # 显式文件清单优先于其它筛选（单篇引用复制用）
        scan = refs.merge_into_scan(data.merge_into_scan(scanner.scan_library()))   # 审计 B1：verified 筛选依赖 p.ref
        doc = refs.snapshot()["files"]
        items, skipped, seen = [], 0, set()
        for t in scan["topics"]:
            for p in t["papers"]:
                fn = p["file"]
                if p.get("is_sm") or p.get("is_dup") or fn in seen:
                    continue
                seen.add(fn)
                if has_filter:
                    if files_f:
                        if fn not in files_f:
                            continue
                    if topics_f and p.get("topic") not in topics_f:
                        continue
                    if minstars and (p.get("rating") or 0) < minstars:
                        continue
                    if status_f and (p.get("status") or "") != status_f:
                        continue
                    if tag_f and tag_f not in (p.get("tags") or []):
                        continue
                    if queue_f and not p.get("queued"):
                        continue
                    if verified_f and not (p.get("ref") or {}).get("verified"):
                        continue
                rec = doc.get(fn)
                if not rec or not (rec.get("title") or rec.get("doi")):
                    skipped += 1
                    continue
                items.append((fn, rec, p.get("path", ""), p))
        if not items:
            raise ValueError("范围内没有可导出的题录（先在待办页跑离线解析/联网补全）")
        if fmt == "bib":
            content = export.bibtex([(a, b, c) for a, b, c, _ in items])
            ext = "bib"
        elif fmt == "ris":
            meta = {fn: {"tags": p.get("tags") or [], "comment": p.get("comment") or ""}
                    for fn, _, _, p in items}
            content = export.ris([(a, b, c) for a, b, c, _ in items], meta=meta)
            ext = "ris"
        elif fmt == "json":
            content = json.dumps(export.csl_items([(a, b, c) for a, b, c, _ in items]),
                                 ensure_ascii=False, indent=1)
            ext = "json"
        else:
            raise ValueError("未知格式: " + fmt)
        name = (query.get("name") or [""])[0] or ("文献库导出_" + data.datetime.now().strftime("%Y%m%d_%H%M"))
        if not name.endswith("." + ext):
            name += "." + ext
        fp, safe, nbytes = export.write_text(name, content)
        return {"count": len(items), "skipped": skipped, "format": fmt,
                "content": content if len(content) < 400000 else None,
                "file": safe, "bytes": nbytes}

    @staticmethod
    def _post_refs(body):
        """题录手工编辑：{file, patch} → refs.update（白名单字段 + verified 切换）。
        验收 m4：首次为某文件建记录时校验其确在库内（防幻影记录）。"""
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        if fn not in refs.load()["files"]:
            phd_files, _ = scanner.scan_phd()
            topics = scanner.scan_topics(phd_files)
            if not any(p["file"] == fn for t in topics for p in t["papers"]):
                raise ValueError("库内不存在该文件: " + fn)
        return refs.update(fn, body.get("patch") or {})

    @staticmethod
    def _post_refs_build(body):
        """离线全量构建：{force:true} 重建非手填/非联网/未核对记录。"""
        return refs.build_offline(force=bool(body.get("force")))

    @staticmethod
    def _post_refs_enrich(body):
        """后台补全：{files:[…]|缺省=全库缺口, online:true|false, pdf:true|false}。"""
        files = body.get("files")
        return refs.start_enrich(files if isinstance(files, list) else None,
                                 use_pdf=bool(body.get("pdf", True)),
                                 online=bool(body.get("online", True)))

    @staticmethod
    def _post_intake(body):
        """P5a 拖拽入库：{name, dataURL, online:true} → intake.receive。"""
        return intake.receive(body.get("name"), body.get("dataURL"),
                              online=bool(body.get("online", True)))

    @staticmethod
    def _post_rename(body):
        """P5b 改名迁移：{file, to} → 文件改名 + refs/userdata/笔记/池键联动 + 详解前缀联动。"""
        return refs.rename_paper(str(body.get("file") or ""), str(body.get("to") or ""))

    @staticmethod
    def _post_pdftext_build(body):
        """P4：后台构建/刷新 PDF 全文缓存（fitz）。"""
        return pdftext.build(background=True)

    @staticmethod
    def _post_export_save(body):
        """P2：前端 citeproc 渲染的参考文献表（markdown）回写导出目录。
        {name, text} → 导出\\<name>，返回 {file, bytes}。"""
        name = str(body.get("name") or "").strip()
        text = str(body.get("text") or "")
        if not name or not text.strip():
            raise ValueError("缺少 name/text")
        if not name.endswith(".md"):
            name += ".md"
        fp, safe, nbytes = export.write_text(name, text)
        return {"file": safe, "bytes": nbytes}

    def _file(self, full, download=None, extra=None):
        ext = os.path.splitext(full)[1].lower()
        ctype = scanner.MIMES.get(ext, "application/octet-stream")
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError:
            return self._send(404, "读取失败", "text/plain")
        if download:
            fn = os.path.basename(full)
            extra = dict(extra or {})
            extra["Content-Disposition"] = f"{download}; filename*=UTF-8''{urllib.parse.quote(fn)}"
        self._send(200, body, ctype, extra)


def main():
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    port = None
    reused = False
    for p in PORT_RANGE:
        try:
            srv = Server(("127.0.0.1", p), Handler)
            port = p
            break
        except OSError:
            if _is_our_server(p):  # 已在运行 → 直接开浏览器，不重复起服务
                webbrowser.open(f"http://127.0.0.1:{p}/")
                print(f"文献库浏览器已在运行：http://127.0.0.1:{p}/ （本次仅打开页面）")
                reused = True
                break
    if reused:
        return
    if port is None:
        print("8765–8780 端口均被占用，请检查后重试。")
        return
    url = f"http://127.0.0.1:{port}/"
    print("=" * 52)
    print("  文献库浏览器")
    print(f"  地址   {url}")
    print(f"  文献库 {scanner.LIB_ROOT}")
    print("  停止   关闭本窗口（或按 Ctrl+C）")
    print("=" * 52)
    # 2026-09-01：支持 LIT_NO_BROWSER=1 静默启动（每日任务重启服务用，不打扰用户）
    if not os.environ.get("LIT_NO_BROWSER"):
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    import backup  # 2026-10-24 P5：userdata 轮换备份（启动一份 + 每 10 分钟检查）
    backup.start_timer()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


if __name__ == "__main__":
    main()
