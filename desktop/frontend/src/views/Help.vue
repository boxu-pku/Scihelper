<script setup>
// Help.vue — 使用说明/关于
</script>
<template>
  <div>
    <h1 class="page-title">使用说明 · 关于</h1>
    <div class="card pane">
      <div class="sec-title">基本</div>
      <ul>
        <li>双击桌面「文献库」图标启动；点窗口 ✕ 即时完全退出。</li>
        <li>与老浏览器版（8765）相互独立、可同时运行：数据同源（文件系统 + refs/userdata JSON），两侧修改互见。</li>
        <li>软件私有缓存（PDF 全文索引、Crossref 缓存）在 文献库浏览器\data\desktop\，删除即自动重建。</li>
      </ul>
      <div class="sec-title">快捷键</div>
      <ul>
        <li><b>Ctrl+K</b> 聚焦全局搜索（题名/详解/笔记/翻译/PDF 正文）</li>
        <li>拖拽 PDF 文件到窗口任意位置 → 自动入库（_待分类 + DOI 识别 + 池核销）</li>
      </ul>
      <div class="sec-title">功能菜单</div>
      <ul>
        <li><b>文献</b>：作者视图 / 重复条目检测 / 题录缺口清单 / 回收站 / 离线构建 / 联网补全（Crossref）/ 全文索引构建</li>
        <li><b>工具</b>：文献池 / 全局检索 / 探索笔记 / 待办速记 / 学习资料</li>
        <li><b>查看</b>：卡片·紧凑·表格三视图、亮暗主题</li>
        <li><b>配色</b>：查看 → 🎨 配色主题…，明暗 × 5 种色调（经典蓝/暖阳橙/青竹绿/紫罗兰/玫瑰红）自由组合，即点即生效并记忆。</li>
      </ul>
      <div class="sec-title">删除与回收站</div>
      <ul>
        <li>文献卡片 / 表格行 / 重复条目页 / 工作台的 🗑 可删除文献：PDF（各主题副本、配套详解、我的笔记）移入 研究文献库\_文献回收站。</li>
        <li>左侧 智能集合 › 回收站 可<b>还原</b>（回原位置，题录/星级/标签/笔记一并恢复）或<b>彻底删除</b>；内容简介条目保留，还原后自动重新配对。</li>
      </ul>
      <div class="sec-title">待办与悬浮小窗</div>
      <ul>
        <li>待办页支持手写待办：完成勾选、备注、紧急度、截止日期、两类分类（日常事务/科研任务）。</li>
        <li>任务完成后可挂<b>结果链接</b>（📎 指到库内文件或文件夹，点击直达）；到期待办在顶栏横幅与待办徽标提醒。</li>
        <li><b>📔 科研日记</b>（待办页右上页签）：按日期回顾完成的待办与读完的文献，每日自动汇总。</li>
        <li>桌面「文献库待办」快捷方式（或 desktop\待办悬浮窗.bat）打开置顶小窗，随记随看；软件用着顺手时也可把它当便签常驻。</li>
      </ul>
      <div class="sec-title">已知边界</div>
      <ul>
        <li>PDF 阅读使用系统默认程序（WPS）打开。</li>
        <li>单文件 exe 打包待 PyInstaller 适配 Python 3.14（便携版 zip 可用）。</li>
      </ul>
      <div class="sec-title">关于</div>
      <p class="muted small">文献库桌面版（P4 形态）· FastAPI + Vue 3 + pywebview · 2026-10-26</p>
    </div>
  </div>
</template>
<style scoped>
.page-title { font-size: 21px; margin-bottom: 12px; }
.pane { padding: 16px 20px; }
.sec-title { font-weight: 600; font-size: 14px; margin: 14px 0 6px; color: var(--text-2); }
ul { padding-left: 20px; font-size: 13px; line-height: 1.9; }
</style>
