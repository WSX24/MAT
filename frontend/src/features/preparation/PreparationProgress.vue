<script setup lang="ts">
import { computed } from 'vue'
import type { Job } from '../../api/teachingTypes'

const props = defineProps<{ job?: Job | null; submitting?: boolean; pollError?: string; lastCheckedAt?: number }>()
const percent = computed(() => {
  const value = Number(props.job?.percent ?? 0)
  return Number.isFinite(value) ? Math.max(0, Math.min(props.job?.status === 'succeeded' ? 100 : 99, value)) : 0
})
const stage = computed(() => props.job?.stage_label || props.job?.stage || '正在读取本节资料')
const updates = computed(() => {
  const unique = new Map((props.job?.updates ?? []).map(update => [update.seq, update]))
  return [...unique.values()].sort((a, b) => a.seq - b.seq).slice(-4)
})
const checked = computed(() => props.lastCheckedAt ? new Date(props.lastCheckedAt).toLocaleTimeString('zh-CN', { hour12: false }) : '')
const currentStep = computed(() => props.job?.status === 'succeeded' ? 2 : props.job?.ppt_status === 'ready' ? 1 : 0)
</script>

<template>
  <div class="preparation-progress" :class="{'is-reconnecting':pollError}">
    <div class="preparation-topline"><span class="preparation-state"><i aria-hidden="true"/>{{ pollError ? '正在重新同步' : submitting ? '正在读取资料' : '正在为你备课' }}</span><span class="preparation-percent">{{ submitting ? '准备中' : `${Math.round(percent)}%` }}</span></div>
    <h2>{{ stage }}</h2>
    <div class="preparation-track" role="progressbar" aria-label="课件准备进度" :aria-valuenow="submitting ? undefined : Math.round(percent)" :aria-valuetext="submitting ? '正在读取本节资料' : `${stage}，阶段进度 ${Math.round(percent)}%`" aria-valuemin="0" aria-valuemax="100">
      <div class="preparation-fill" :class="{'is-indeterminate':submitting}" :style="{width:submitting?'35%':`${percent}%`}"/>
    </div>
    <ol class="preparation-steps" aria-label="准备流程"><li v-for="(label,index) in ['制作课件','编写讲解脚本','准备完成']" :key="label" :class="{'is-current':index===currentStep,'is-done':index<currentStep}"><span>{{ index < currentStep ? '✓' : String(index+1).padStart(2,'0') }}</span>{{ label }}</li></ol>
    <div class="preparation-notes">
      <div class="preparation-notes-heading"><span>准备进展</span><span v-if="checked" aria-hidden="true">{{ checked }} 同步</span></div>
      <TransitionGroup v-if="updates.length" name="preparation-note" tag="ol" class="preparation-update-list" aria-live="polite" aria-relevant="additions">
        <li v-for="(update,index) in updates" :key="update.seq" :class="{'is-latest':index===updates.length-1}"><i aria-hidden="true"/><p>{{ update.message }}</p></li>
      </TransitionGroup>
      <p v-else class="preparation-initial-note" aria-live="polite">{{ submitting ? '正在读取教学设计，并查找与你相关的学习资料。' : `当前阶段：${stage}。有新进展时会在这里更新。` }}</p>
    </div>
    <p v-if="pollError" class="preparation-connection" role="status">暂时无法同步进度，正在自动重试。任务仍会在后台继续。</p>
    <p class="preparation-footnote">进度按实际工作阶段更新，个别阶段可能需要多一些时间。你可以离开页面，稍后回来查看。</p>
  </div>
</template>

<style scoped>
.preparation-progress{width:min(100%,590px);margin:18px auto 0;text-align:left}
.preparation-topline{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:12px}
.preparation-state{display:flex;align-items:center;gap:8px;color:var(--accent);font-size:12px;font-weight:550}
.preparation-state i{width:7px;height:7px;border-radius:50%;background:currentColor;box-shadow:0 0 0 4px color-mix(in oklch,var(--accent) 8%,transparent);animation:preparation-breathe 2.4s ease-in-out infinite}
.preparation-percent{font-family:var(--font-mono);font-size:20px;font-variant-numeric:tabular-nums;color:var(--fg);letter-spacing:-.04em}
.preparation-progress h2{margin:0 0 20px;font-size:20px;font-weight:620;line-height:1.5;letter-spacing:-.02em}
.preparation-track{height:7px;overflow:hidden;isolation:isolate;border-radius:20px;background:color-mix(in oklch,var(--accent) 9%,var(--surface));position:relative}
.preparation-fill{height:100%;border-radius:inherit;background:var(--accent);position:relative;overflow:hidden;transition:width 650ms cubic-bezier(.22,.61,.36,1)}
.preparation-fill:after{content:'';position:absolute;inset:0;transform:translateX(-100%);background:linear-gradient(100deg,transparent,rgba(255,255,255,.42),transparent);animation:preparation-shimmer 2.6s ease-in-out infinite}
.preparation-fill.is-indeterminate{animation:preparation-indeterminate 2.3s ease-in-out infinite}
.preparation-steps{display:flex;justify-content:space-between;gap:12px;margin:17px 0 26px;padding:0;list-style:none}
.preparation-steps li{display:flex;gap:7px;align-items:center;font-size:11px;color:var(--meta,var(--muted))}
.preparation-steps li span{font-family:var(--font-mono);font-size:10px;opacity:.7}
.preparation-steps li.is-current,.preparation-steps li.is-done{color:var(--accent)}
.preparation-steps li.is-current{font-weight:600}
.preparation-notes{padding:18px 20px;border:1px solid var(--border-soft,var(--border));border-radius:10px;background:color-mix(in oklch,var(--bg) 65%,var(--surface))}
.preparation-notes-heading{display:flex;justify-content:space-between;gap:12px;margin-bottom:13px;font-size:11px;color:var(--muted)}
.preparation-notes-heading>span:last-child{font-size:10px;font-variant-numeric:tabular-nums}
.preparation-update-list{list-style:none;margin:0;padding:0;position:relative}
.preparation-update-list li{display:flex;gap:10px;align-items:baseline;margin-top:9px;color:var(--muted)}
.preparation-update-list li i{flex:0 0 4px;width:4px;height:4px;background:currentColor;border-radius:50%;align-self:flex-start;margin-top:8px;opacity:.4}
.preparation-update-list li p,.preparation-initial-note{font-size:12px;line-height:1.8;margin:0;overflow-wrap:anywhere}
.preparation-update-list li.is-latest{color:var(--fg)}
.preparation-update-list li.is-latest i{background:var(--accent);opacity:1}
.preparation-footnote,.preparation-connection{font-size:11px;line-height:1.8;margin:14px 0 0;color:var(--muted)}
.preparation-connection{color:var(--accent)}
.is-reconnecting .preparation-fill:after{animation-play-state:paused}
.preparation-note-enter-active,.preparation-note-leave-active,.preparation-note-move{transition:opacity 300ms ease,transform 300ms ease}
.preparation-note-enter-from,.preparation-note-leave-to{opacity:0;transform:translateY(5px)}
.preparation-note-leave-active{position:absolute}
@keyframes preparation-shimmer{to{transform:translateX(100%)}}
@keyframes preparation-breathe{50%{opacity:.45;box-shadow:0 0 0 6px color-mix(in oklch,var(--accent) 4%,transparent)}}
@keyframes preparation-indeterminate{0%,100%{transform:translateX(-80%)}50%{transform:translateX(270%)}}
@media(max-width:480px){.preparation-notes{padding:15px}.preparation-steps{gap:6px}.preparation-steps li{gap:4px;font-size:10px}.preparation-progress h2{font-size:18px}}
@media(prefers-reduced-motion:reduce){.preparation-progress *,.preparation-progress :after{animation:none!important;transition:none!important}.preparation-fill.is-indeterminate{transform:translateX(80%)}}
</style>
