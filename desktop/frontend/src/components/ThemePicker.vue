<script setup>
// ThemePicker.vue — 外观选择：明暗（浅/深）× 色调（5 套 palette），即点即生效
import { computed } from "vue"
import { state, PALETTES, setPalette, toggleTheme } from "../store"

defineProps({ show: Boolean })
const emit = defineEmits(["close"])
const isDark = computed(() =>
  (state.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark")
function pickMode(dark) {
  if (dark !== isDark.value) toggleTheme()
}
</script>

<template>
  <div v-if="show" class="tp-mask" @click.self="emit('close')">
    <div class="tp card">
      <div class="tp-head">
        <b>🎨 外观</b>
        <button class="ghost small" @click="emit('close')">✕</button>
      </div>

      <div class="tp-sec">明暗</div>
      <div class="tp-row">
        <button class="tp-mode" :class="{ on: !isDark }" @click="pickMode(false)">
          <span class="tp-ico">☀️</span>浅色
        </button>
        <button class="tp-mode" :class="{ on: isDark }" @click="pickMode(true)">
          <span class="tp-ico">🌙</span>深色
        </button>
      </div>

      <div class="tp-sec">色调</div>
      <div class="tp-grid">
        <button v-for="(p, k) in PALETTES" :key="k" class="tp-pal" :class="{ on: state.palette === k }" @click="setPalette(k)">
          <span class="tp-card-preview" :style="{ background: p.bg }">
            <span class="tp-dot" :style="{ background: p.dot }"></span>
          </span>
          <span>{{ p.label }}</span>
        </button>
      </div>
      <div class="muted small" style="margin-top:10px">色调立即生效并记忆；待办页与悬浮小窗保持专属暖色。</div>
    </div>
  </div>
</template>

<style scoped>
.tp-mask { position: fixed; inset: 0; z-index: 160; background: rgba(0,0,0,.32);
  display: flex; align-items: center; justify-content: center; }
.tp { width: 460px; max-width: 92vw; padding: 16px 18px; }
.tp-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; font-size: 16px; }
.tp-sec { font-size: 12px; color: var(--text-3); font-weight: 600; letter-spacing: .06em; margin: 12px 0 8px; }
.tp-row { display: flex; gap: 8px; }
.tp-mode { flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px;
  padding: 9px 0; font-size: 13.5px; cursor: pointer;
  border: 1px solid var(--border); border-radius: var(--radius-s); background: var(--bg-card); color: var(--text-2); }
.tp-mode:hover { border-color: var(--border-strong); }
.tp-mode.on { border-color: var(--primary); color: var(--primary); background: var(--primary-soft); font-weight: 600; }
.tp-ico { font-size: 15px; }
.tp-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; }
.tp-pal { display: flex; flex-direction: column; align-items: center; gap: 6px;
  padding: 10px 4px 8px; font-size: 12px; color: var(--text-2); cursor: pointer;
  border: 2px solid transparent; border-radius: var(--radius-s); background: transparent; }
.tp-pal:hover { background: var(--bg-hover); }
.tp-pal.on { border-color: var(--primary); background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.tp-card-preview { width: 44px; height: 32px; border-radius: 7px; border: 1px solid var(--border);
  display: flex; align-items: center; justify-content: center; }
.tp-dot { width: 16px; height: 16px; border-radius: 50%; box-shadow: 0 1px 3px rgba(0,0,0,.2); }
</style>
