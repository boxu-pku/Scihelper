<script setup>
import { onMounted, computed, defineAsyncComponent, ref, watch } from "vue"
import SideNav from "./components/SideNav.vue"
import DetailPanel from "./components/DetailPanel.vue"
import Dashboard from "./views/Dashboard.vue"
import TopicView from "./views/TopicView.vue"
import AllPapers from "./views/AllPapers.vue"
import Search from "./views/Search.vue"
import Pool from "./views/Pool.vue"
import Workbench from "./views/Workbench.vue"
import Todos from "./views/Todos.vue"
import Notes from "./views/Notes.vue"
import Feedback from "./views/Feedback.vue"
import TodoFloat from "./views/TodoFloat.vue"
import TodoBall from "./views/TodoBall.vue"
import Export from "./views/Export.vue"
import Journal from "./views/Journal.vue"
import Docs from "./views/Docs.vue"
import Authors from "./views/Authors.vue"
import Dupes from "./views/Dupes.vue"
import Missing from "./views/Missing.vue"
import Help from "./views/Help.vue"
import Smart from "./views/Smart.vue"
import Trash from "./views/Trash.vue"
import Inbox from "./views/Inbox.vue"
import Daily from "./views/Daily.vue"
import MenuBar from "./components/MenuBar.vue"
import Placeholder from "./components/Placeholder.vue"
import AIChat from "./components/AIChat.vue"
import { apiPost } from "./api"
import { state, initRouter, refreshData, refreshTasks, syncUi, applyTheme, toggleTheme, nav, refreshAiLive } from "./store"

const searchQ = ref("")
const PdfReader = defineAsyncComponent(() => import("./views/PdfReader.vue"))
const view = computed(() => state.route.view)
const known = ["dashboard", "topic", "all", "search", "pool", "workbench", "todos", "notes", "feedback", "todofloat", "todoball", "export", "journal", "docs", "authors", "dupes", "missing", "help", "smart", "trash", "inbox", "daily"]
const active = computed(() => known.includes(view.value) ? view.value : "")
const QUICK = [
  { key: "dashboard", label: "总览", hash: "#/dashboard" },
  { key: "all", label: "全部文献", hash: "#/all" },
  { key: "pool", label: "文献池", hash: "#/pool" },
  { key: "journal", label: "探索笔记", hash: "#/journal" },
  { key: "todos", label: "待办", hash: "#/todos" },
  { key: "docs", label: "学习资料", hash: "#/docs" },
  { key: "ai", label: "✨ AI 助手", act: "ai" },   // 2026-11-10：全局 AI 对话抽屉（简化版 zcode）
]

// ---- 顶栏「✨ AI 助手」实时徽标（2026-11-24）----
// 用户报"看不到后台进行的情况"：此前只有开着抽屉才看得见批次进度与 AI 是否在干活，抽屉一关毫无迹象。
// 现在关着抽屉也有三类迹象：后台梳理批次 ⏳ 4/11、AI 处理中/等你确认 ⏳、关着期间的新汇报 💬。
const aiSort = computed(() => state.aiLive.sort && state.aiLive.sort.running ? state.aiLive.sort : null)
const aiBusy = computed(() => !!aiSort.value || state.aiLive.chat || state.aiLive.pending)
const aiSeen = ref({ sid: "", count: 0 })   // 抽屉开着时"已读"到的消息数（换了会话则重新计）
watch(() => [state.aiChat.open, state.aiLive.count, state.aiLive.session], ([open, count, sid]) => {
  if (open || aiSeen.value.sid !== sid) aiSeen.value = { sid, count }
}, { immediate: true })
watch(() => state.aiChat.open, (open, was) => {   // 关抽屉那一刻立即取一次最新消息数记为已读——
  if (!open && was) refreshAiLive().then(() => {  // 别把关抽屉前最后一两秒里就已出现的消息误报成新汇报
    aiSeen.value = { sid: state.aiLive.session, count: state.aiLive.count }
  })
})
const aiUnread = computed(() => state.aiChat.open ? 0 : Math.max(0, state.aiLive.count - aiSeen.value.count))
const aiTitle = computed(() => {
  const s = aiSort.value
  if (s) return `AI 梳理批次在后台进行：已完成 ${s.done}/${s.total}${s.stage ? `（当前：${s.stage}）` : ""}——点击查看，结束后 AI 会自动汇报`
  if (state.aiLive.pending) return "AI 等你确认一个写操作（3 分钟不响应视为拒绝）——点击处理"
  if (state.aiLive.chat) return `AI 正在处理：${state.aiLive.activity || "思考中…"}——点击查看`
  if (aiUnread.value) return `AI 有新汇报（你不在这里时产生了 ${aiUnread.value} 条新消息）——点击查看`
  return "打开 AI 对话抽屉（对话式管理文献库；未配置时先引导 AI 设置）"
})

// 拖拽入库（P5a 移植）：仅拦截文件拖拽（Files types 守卫，不影响输入框文字拖动）
const dragDepth = ref(0)
const intakeBusy = ref(false)
const menuMsg = ref("")
const intakeMsg = ref("")
function onDragEnter(e) {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return
  dragDepth.value++
}
function onDragOver(e) {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return
  e.preventDefault()
}
function onDragLeave() { if (dragDepth.value > 0) dragDepth.value-- }
async function onDrop(e) {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return
  e.preventDefault()
  dragDepth.value = 0
  const files = [...(e.dataTransfer?.files || [])].filter(f => /\.pdf$/i.test(f.name))
  if (!files.length) { intakeMsg.value = "只支持 PDF 文件"; setTimeout(() => intakeMsg.value = "", 2500); return }
  intakeBusy.value = true
  try {
    for (const f of files) {
      const dataURL = await new Promise((ok, no) => {
        const r = new FileReader()
        r.onload = () => ok(r.result); r.onerror = no
        r.readAsDataURL(f)
      })
      const r = await apiPost("/api/intake", { name: f.name, dataURL, online: true })
      intakeMsg.value = "✓ " + f.name + (r.file ? " → " + r.file : "") + (r.theme ? "（建议主题：" + r.theme + "）" : "")
    }
    await refreshData()
  } catch (err) {
    intakeMsg.value = "✗ 入库失败：" + err.message
  } finally {
    intakeBusy.value = false
    setTimeout(() => intakeMsg.value = "", 5000)
  }
}
function doSearch() {
  const q = searchQ.value.trim()
  if (q) nav(`/search?q=${encodeURIComponent(q)}`)
}

// 到期提醒横幅：未完成到期（今天+逾期）时显示；当天关闭后不再弹
const todayStr = new Date().toISOString().slice(0, 10)
const dueDismissed = ref(localStorage.getItem("lit-due-dismiss") === todayStr)
const showDueBanner = computed(() => state.dueAlert > 0 && !dueDismissed.value)
function dismissDue() {
  dueDismissed.value = true
  localStorage.setItem("lit-due-dismiss", todayStr)
}

onMounted(() => {
  applyTheme()
  syncUi()           // 外观真源在后端（WebView2 localStorage 跨启动丢失）
  initRouter(() => {})
  refreshData()
  refreshTasks()   // 手动待办 + 到期统计（徽标/横幅）
  setInterval(refreshTasks, 5 * 60 * 1000)
  refreshAiLive()  // 顶栏 AI 实时徽标（后台批次进度 / AI 是否在干活 / 新汇报）：轻接口，3 秒一刷
  setInterval(refreshAiLive, 3000)
  addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      // 编辑场景豁免（2026-10-27）：Vditor/输入框内 Ctrl+K 是编辑器快捷键
      // （链接等），不得被全局检索抢占
      const t = e.target
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) ||
          t.closest?.(".vditor"))) return
      e.preventDefault()
      document.querySelector(".global-search")?.focus()
    }
  })
  // 软件窗口心跳：launcher 以 Edge --app 打开时 URL 带 ?app=1；窗口关闭 → 心跳消失
  // → 后端看门狗自动完全退出。普通浏览器访问（无标记）不启用，服务常驻。
  if (new URLSearchParams(location.search).get("app") === "1") {
    const beat = () => fetch("/api/watchdog", { method: "POST" }).catch(() => {})
    beat()
    setInterval(beat, 2000)
  }
})
</script>

<template>
  <!-- 悬浮待办小窗（launcher --float）：独立精简壳，无顶栏/侧栏 -->
  <TodoFloat v-if="view === 'todofloat'" />
  <TodoBall v-else-if="view === 'todoball'" />

  <div v-else class="app-shell" @dragenter="onDragEnter" @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
    <div v-if="dragDepth" class="drop-overlay">
      <div class="drop-hint">📥 松手入库（PDF → _待分类，自动 DOI→Crossref→题录→池核销）</div>
    </div>
    <div v-if="intakeMsg || intakeBusy" class="intake-toast">{{ intakeBusy ? "入库中…" : intakeMsg }}</div>
    <div v-if="menuMsg" class="intake-toast" @click="menuMsg = ''">{{ menuMsg }}</div>
    <div v-if="showDueBanner" class="due-banner" @click="nav('/todos')">
      <span>⏰ {{ state.dueAlert }} 项待办已逾期，去看看</span>
      <button class="due-x" title="今天不再提醒" @click.stop="dismissDue">✕</button>
    </div>
    <header class="topbar">
      <div class="tb-row">
        <a class="brand" href="#/dashboard">科研通</a>
        <MenuBar @action="m => menuMsg = m" />
        <span class="tb-flex"></span>
        <button class="ghost icon-btn" :title="state.theme === 'dark' ? '切换亮色' : '切换暗色'"
                @click="toggleTheme">{{ state.theme === "dark" ? "☀️" : "🌙" }}</button>
      </div>
      <div class="tb-row">
        <nav class="menubar">
          <template v-for="m in QUICK" :key="m.key">
            <button v-if="m.act === 'ai'" class="mb-ai" :class="{ on: state.aiChat.open, busy: aiBusy }"
                    :title="aiTitle"
                    @click="state.aiChat.open = !state.aiChat.open">{{ m.label }}<span v-if="aiSort" class="menu-badge run" data-ai="sort">⏳ {{ aiSort.done }}/{{ aiSort.total }}</span><span v-else-if="state.aiLive.chat || state.aiLive.pending" class="menu-badge run" data-ai="busy">⏳</span><span v-if="aiUnread" class="menu-badge new" data-ai="unread">💬 {{ aiUnread }}</span><span v-if="state.inboxCnt" class="menu-badge">{{ state.inboxCnt }}</span></button>
            <a v-else :href="m.hash"
               :class="{ on: active === m.key }">{{ m.label }}<template v-if="m.key === 'pool' && state.data?.pool_pending">
<span class="menu-badge">{{ state.data.pool_pending }}</span></template><template v-if="m.key === 'todos' && state.dueAlert">
<span class="menu-badge">{{ state.dueAlert }}</span></template></a>
          </template>
        </nav>
        <span class="tb-flex"></span>
      </div>
      <div class="tb-row">
        <div class="search-wrap">
          <input v-model="searchQ" class="global-search" placeholder="检索文献、详解、笔记、PDF 正文…（Ctrl+K）"
                 @keydown.enter="doSearch" />
        </div>
      </div>
    </header>

    <div class="layout">
      <SideNav v-show="!state.hideNav && !['reader', 'manual'].includes(view)" :active="active" />
      <main class="content fade-in" :class="{ 'reader-content': view === 'reader' || view === 'manual' }">
        <iframe v-if="view === 'manual'" class="manual-frame" title="科研通中文用户手册" src="/manual/index.html"></iframe>
        <div v-else-if="state.loadError" class="empty-box">数据加载失败：{{ state.loadError }}<br />
          <button class="primary" style="margin-top:10px" @click="refreshData">重试</button></div>
        <template v-else-if="state.data">
          <Dashboard v-if="view === 'dashboard'" />
          <TopicView v-else-if="view === 'topic'" />
          <AllPapers v-else-if="view === 'all'" />
          <Search v-else-if="view === 'search'" />
          <PdfReader v-else-if="view === 'reader'" :key="JSON.stringify([state.route.id, state.route.path, state.route.page, state.route.excerpt])"
                     :attachment-id="state.route.id" :path="state.route.path" :requested-page="state.route.page" :excerpt-id="state.route.excerpt" :return-to="state.route.returnTo" />
          <Pool v-else-if="view === 'pool'" />
          <Workbench v-else-if="view === 'workbench'" />
          <Todos v-else-if="view === 'todos'" />
          <Notes v-else-if="view === 'notes'" />
          <Feedback v-else-if="view === 'feedback'" />
          <Export v-else-if="view === 'export'" />
          <Journal v-else-if="view === 'journal'" />
          <Docs v-else-if="view === 'docs'" />
          <Authors v-else-if="view === 'authors'" />
          <Dupes v-else-if="view === 'dupes'" />
          <Missing v-else-if="view === 'missing'" />
          <Help v-else-if="view === 'help'" />
          <Smart v-else-if="view === 'smart'" />
          <Trash v-else-if="view === 'trash'" />
          <Inbox v-else-if="view === 'inbox'" />
          <Daily v-else-if="view === 'daily'" />
          <Placeholder v-else :view="view" />
        </template>
        <div v-else class="empty-box">正在加载文献库数据…</div>
      </main>
      <!-- 探索笔记右侧无文献详情可言（2026-10-27 用户反馈白占地方），仅论文相关页显示 -->
      <DetailPanel v-show="!state.hideNav && !['reader', 'manual', 'journal', 'todos', 'notes', 'feedback', 'help', 'inbox', 'daily'].includes(view)" />
    </div>
    <!-- 2026-11-10：全局 AI 对话抽屉（fixed 右侧，不占布局流） -->
    <AIChat />
  </div>
</template>

<style scoped>
.app-shell { height: 100%; display: flex; flex-direction: column; }
.topbar {
  display: flex; flex-direction: column;
  background: var(--bg-card);
  border-bottom: 1px solid var(--border);
}
.tb-row {
  display: flex; align-items: center; gap: 10px;
  padding: 4px 14px;
}
.tb-row + .tb-row { border-top: 1px solid var(--border); }
.tb-flex { flex: 1; }
.quick-link {
  font-size: 13px; color: var(--text-2); text-decoration: none;
  padding: 4px 12px; border-radius: 999px; border: 1px solid var(--border);
  background: var(--bg-card);
}
.quick-link:hover { border-color: var(--border-strong); color: var(--text); text-decoration: none; }
.quick-link.on { background: var(--primary-soft); color: var(--primary); border-color: transparent; font-weight: 600; }
.brand { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 16px; }
.brand-logo { font-size: 20px; }
.menubar { display: flex; align-items: center; gap: 2px; flex: 1; min-width: 0; flex-wrap: wrap; }
.menubar a {
  font-size: 14px; color: var(--text-2); text-decoration: none;
  padding: 6px 14px; border-radius: 999px; white-space: nowrap;
  border: 1px solid transparent;
}
.menubar a:hover { border-color: var(--border); }
.menubar a:hover { background: var(--bg-hover); color: var(--text); text-decoration: none; }
.menubar a.on { background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.menubar button.mb-ai {   /* ✨ AI 梳理快捷按钮：与 a 同款外观，可点击触发面板 */
  font-size: 14px; color: var(--text-2); padding: 6px 14px; border-radius: 999px;
  white-space: nowrap; border: 1px solid transparent; background: transparent; cursor: pointer;
}
.menubar button.mb-ai:hover { background: var(--bg-hover); color: var(--text); border-color: var(--border); }
.menubar button.mb-ai.on { background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.menu-badge {
  display: inline-block; margin-left: 4px; font-size: 11.5px;
  background: var(--warn-soft); color: var(--warn);
  border-radius: 999px; padding: 0 5px;
}
/* AI 实时徽标（2026-11-24）：后台批次/处理中用主色并缓慢呼吸，新汇报用成功色 */
.menu-badge.run { background: var(--primary-soft); color: var(--primary); font-weight: 700; animation: ai-breathe 1.8s ease-in-out infinite; }
.menu-badge.new { background: color-mix(in srgb, var(--ok, #4a8) 14%, transparent); color: var(--ok, #4a8); font-weight: 700; }
@keyframes ai-breathe { 0%, 100% { opacity: 1; } 50% { opacity: .5; } }
.search-wrap { display: flex; align-items: center; flex: 1; }
.global-search { width: 100%; padding: 8px 16px; border-radius: 999px; font-size: 14px; }
.icon-btn { font-size: 17px; padding: 6px 10px; }
.drop-overlay { position: fixed; inset: 0; z-index: 90; background: color-mix(in srgb, var(--primary) 12%, transparent);
  display: flex; align-items: center; justify-content: center; pointer-events: none; }
.drop-hint { font-size: 16px; font-weight: 600; color: var(--primary); background: var(--bg-card);
  border: 2px dashed var(--primary); border-radius: var(--radius); padding: 18px 34px; }
.intake-toast { position: fixed; right: 20px; bottom: 20px; z-index: 95; background: var(--bg-card);
  border: 1px solid var(--border-strong); border-radius: var(--radius); box-shadow: var(--shadow-2);
  padding: 10px 16px; font-size: 13px; max-width: 420px; }
.due-banner { position: fixed; top: 14px; right: 20px; z-index: 96; cursor: pointer;
  display: flex; align-items: center; gap: 12px;
  background: linear-gradient(135deg, #f9e9d8, #fdf3e3); color: #b46a2e;
  border: 1px solid #e8c9a4; border-radius: 12px; box-shadow: var(--shadow-2);
  padding: 10px 14px; font-size: 13.5px; font-weight: 600; }
[data-theme="dark"] .due-banner { background: linear-gradient(135deg, #45311c, #3a2a18); color: #ebad74; border-color: #5a4a30; }
.due-banner:hover { filter: brightness(.98); }
.due-x { background: transparent; border: none; color: inherit; opacity: .6; cursor: pointer; font-size: 13px; }
.due-x:hover { opacity: 1; }
.layout { flex: 1; display: flex; min-height: 0; }
.content { flex: 1; min-width: 0; overflow: auto; padding: 20px 24px; }
.content.reader-content { padding: 0; overflow: hidden; }
.manual-frame { display: block; width: 100%; height: 100%; border: 0; }
/* 整页沉浸（探索笔记 RN 模式）：去掉内容内边距，页面即工作台 */
.layout.fullpage .content { padding: 0; overflow: hidden; }
</style>
