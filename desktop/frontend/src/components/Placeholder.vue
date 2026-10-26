<script setup>
defineProps({ view: String })
const names = {
  search: "全局检索",
  pool: "文献池",
  workbench: "工作台",
  export: "引用导出",
  journal: "探索笔记",
  todos: "待办速记",
}
</script>

<template>
  <div class="empty-box">
    <div style="font-size:30px;margin-bottom:10px">🚧</div>
    <div style="font-weight:600">{{ names[view] || view }} · P3 交付</div>
    <div class="muted small" style="margin-top:6px">
      本页在新前端 P3 阶段迁移。当前可临时使用
      <a :href="'/static/index.html' + location.hash" target="_blank">老版界面</a> 操作同一份数据。
    </div>
  </div>
</template>
