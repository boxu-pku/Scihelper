<script setup>
// Help.vue — 使用说明/关于
</script>
<template>
  <div>
    <h1 class="page-title">使用说明 · 关于</h1>
    <div class="card pane">
      <div class="sec-title">基本</div>
      <ul>
        <li>双击桌面「科研通」启动。旧版用户可以直接打开原来的库。</li>
        <li>与老浏览器版（8765）相互独立、可同时运行：数据同源（文件系统 + refs/userdata JSON），两侧修改互见。</li>
        <li>软件私有缓存（PDF 全文索引、Crossref 缓存）在 文献库浏览器\data\desktop\，删除即自动重建。</li>
      </ul>
      <div class="sec-title">快捷键</div>
      <ul>
        <li><b>Ctrl+K</b> 聚焦全局搜索框。输入原文、图表说明或批注后按回车，在「我的摘录」中点击出处即可定位。</li>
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
        <li>从开始菜单打开「科研通待办」，或运行 desktop\待办悬浮窗.bat，就能使用置顶小窗。</li>
      </ul>
      <div class="sec-title">PDF 精读</div>
      <ul>
        <li>点击文献标题或工作台里的「精读 PDF」即可在窗口内阅读。点击全文检索结果中的页码可直达原页。</li>
        <li>可翻页、输入页码、调整缩放并选择原文。再次打开会回到上次阅读的位置。扫描件可逐页查看，选字需要文件自带文本层。</li>
        <li>在同一页拖选文字，点「高亮」「批注」或「翻译」。可以沿一行选字，也可以在同栏向上或向下拖选多行。</li>
        <li>单击或右键点原页标记，可直接编辑或删除批注。右侧摘录列表也有这两个按钮。原文选错时，点选列表中的批注，点「重新选取原文」，拖选后保存。原笔记中的出处会跳到新位置。</li>
        <li>「翻译」将选段发送给 AI 设置中的模型。可将简体中文译文和自己的批注一起保存到笔记。扫描页和图表可以用「框选图表」拖出矩形。</li>
        <li>鼠标停在篇内引文上，或用 Tab 聚焦链接，可预览目标页。点击引文或目录条目后，点「返回阅读位置」可回到原行和原缩放。</li>
        <li>保存后可把摘录加入论文笔记、探索笔记或阅读矩阵。点击笔记里的「回到原文」可以重新查看选区。「导出 Markdown」将本篇摘录写入库内的 文献库浏览器\导出 文件夹。</li>
        <li>阅读记录随库保存在 文献库浏览器\data\reading.sqlite3。工具栏的「外部打开（WPS）」可调用本机阅读软件。</li>
        <li>在摘录面板或探索笔记点击「导出带图笔记 ZIP」。解压后用 Markdown 阅读器打开「笔记.md」即可查看图框、批注与出处。</li>
      </ul>
      <div class="sec-title">引用与参考文献表</div>
      <p class="muted small">从工作台的「复制引用」选择样式，或在「引用导出」生成参考文献表。六种样式均可离线使用。</p>
      <div class="sec-title">关于</div>
      <p class="muted small">科研通 0.6.1 · PDF 阅读由 Mozilla PDF.js 提供</p>
    </div>
  </div>
</template>
<style scoped>
.page-title { font-size: 21px; margin-bottom: 12px; }
.pane { padding: 16px 20px; }
.sec-title { font-weight: 600; font-size: 14px; margin: 14px 0 6px; color: var(--text-2); }
ul { padding-left: 20px; font-size: 13px; line-height: 1.9; }
</style>
