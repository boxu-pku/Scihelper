<script setup>
// TodoBall.vue — 悬浮球（#/todoball，78×78 无边框小窗）：数字徽标常驻，点击展开
// 2026-11-01：拖拽不再误触展开——球体是拖动区，拖完松手浏览器仍会在按钮上
// 补发 click（窗口随鼠标平移，视口坐标全程不变，clientX 判不了位移），
// 必须用屏幕坐标：按下点 screenX/Y 与 click 时位移 >6px 视为拖拽，忽略。
import { computed, onMounted, reactive } from "vue"
import { state, refreshTasks, nav } from "../store"

onMounted(refreshTasks)
const open_ = computed(() => (state.tasks || []).filter(t => !t.done))
const dueN = computed(() => state.dueAlert || 0)

const press = reactive({ x: 0, y: 0 })
function onDown(e) { press.x = e.screenX; press.y = e.screenY }

async function expandToWin(e) {
  // e.detail=0 是键盘合成的 click（无鼠标轨迹），不作拖拽判定
  if (e && e.detail && (Math.abs(e.screenX - press.x) > 6 || Math.abs(e.screenY - press.y) > 6)) return
  try { await window.pywebview?.api?.expand() } catch (err) { /* 非 float 宿主 */ }
  nav("/todofloat")
}
</script>

<template>
  <div class="ball-wrap">
    <div class="ball pywebview-drag-region" :class="{ due: dueN > 0 }">
      <button class="ball-core" title="点击展开待办小窗（拖动球身可移动）"
              @mousedown="onDown" @click="expandToWin">
        <span class="ball-num">{{ open_.length > 9 ? "9+" : open_.length }}</span>
        <span class="ball-sub">待办</span>
        <span v-if="dueN" class="ball-dot" :title="dueN + ' 项到期'">{{ dueN > 9 ? "9+" : dueN }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.ball-wrap { height: 100vh; background: transparent; overflow: hidden; }
.ball { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; }
.ball-core {
  position: relative; width: 58px; height: 58px; border-radius: 50%;
  border: none; cursor: pointer; color: #fff;
  background: linear-gradient(135deg, #ef9d5e, #d9722f);
  box-shadow: 0 3px 12px rgba(180, 90, 30, .45);
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  transition: transform .15s, box-shadow .15s;
}
.ball-core:hover { transform: scale(1.06); box-shadow: 0 4px 16px rgba(180, 90, 30, .6); }
.ball.due .ball-core { background: linear-gradient(135deg, #e5734c, #c74e2c); }
.ball-num { font-size: 20px; font-weight: 700; line-height: 1; }
.ball-sub { font-size: 10px; opacity: .9; margin-top: 1px; }
.ball-dot { position: absolute; top: -3px; right: -3px; min-width: 18px; height: 18px;
  border-radius: 999px; background: #d02f2f; color: #fff; font-size: 11px; font-weight: 700;
  display: flex; align-items: center; justify-content: center; padding: 0 4px;
  border: 2px solid #fffdf8; box-sizing: content-box; }
</style>
