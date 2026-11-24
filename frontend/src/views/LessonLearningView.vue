<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { ApiError } from '../api/client'
import { actionLabels, errorText, formatClock, teaching } from '../api/teaching'
import type { Recap, SessionCreated, UnitView } from '../api/teachingTypes'
import LiveClassroom from '../features/classroom/LiveClassroom.vue'
import ReplayClassroom from '../features/classroom/ReplayClassroom.vue'

const route=useRoute()
const unit=ref<UnitView|null>(null)
const loading=ref(true)
const busy=ref(false)
const error=ref('')
const skipWarning=ref(false)
const live=ref<SessionCreated|null>(null)
const replaySession=ref('')
const report=ref<Recap|null>(null)
let disposed=false
let timer:ReturnType<typeof setTimeout>|undefined
let loadVersion=0
const waiting=computed(()=>unit.value?.action==='view_preparation'||['queued','running'].includes(unit.value?.job?.status ?? ''))
function stopPolling(){if(timer)clearTimeout(timer);timer=undefined}
async function resolveUnitId():Promise<string>{
  if(typeof route.params.unitId==='string')return route.params.unitId
  const detail=await teaching.course(String(route.params.id))
  const chapter=detail.chapters[Number(route.params.unitNumber)-1]
  const selected=chapter?.units[Number(route.params.lessonNumber)-1]
  if(!selected)throw new Error('没有找到这个小节，请返回课程重新选择。')
  return selected.id
}
async function refresh(){
  if(!unit.value||disposed)return
  const version=loadVersion
  const id=unit.value.id
  stopPolling()
  try{
    const result=await teaching.unit(id)
    if(disposed||version!==loadVersion)return
    unit.value=result;error.value=''
    if(waiting.value)timer=setTimeout(()=>{void refresh()},1500)
  }catch(cause){if(!disposed&&version===loadVersion)error.value=errorText(cause)}
}
async function load(){
  const version=++loadVersion
  stopPolling();loading.value=true;unit.value=null;error.value='';live.value=null;replaySession.value='';report.value=null;skipWarning.value=false
  try{
    const id=await resolveUnitId()
    const result=await teaching.unit(id)
    if(disposed||version!==loadVersion)return
    unit.value=result
    if(waiting.value)timer=setTimeout(()=>{void refresh()},1500)
  }catch(cause){if(!disposed&&version===loadVersion)error.value=errorText(cause)}finally{if(version===loadVersion)loading.value=false}
}
async function generate(confirm=false){
  if(!unit.value||busy.value)return
  busy.value=true;error.value='';skipWarning.value=false
  try{
    const job=unit.value.action==='retry_script' ? await teaching.retryScript(unit.value.id) : await teaching.generatePpt(unit.value.id,confirm)
    unit.value={...unit.value,action:'view_preparation',job}
    await refresh()
  }catch(cause){
    if(cause instanceof ApiError&&cause.code==='out_of_order')skipWarning.value=true
    else error.value=errorText(cause)
  }finally{busy.value=false}
}
async function start(){
  if(!unit.value||busy.value)return
  busy.value=true;error.value='';report.value=null
  try{live.value=await teaching.start(unit.value.id)}catch(cause){error.value=errorText(cause)}finally{busy.value=false}
}
async function showReplay(){
  if(!unit.value?.learning.session_id){error.value='没有找到这次课堂的历史会话。';return}
  replaySession.value=unit.value.learning.session_id
  try{report.value=await teaching.report(replaySession.value)}catch{ /* Replay can still be opened when a report is unavailable. */ }
}
async function ended(recap:Recap){live.value=null;report.value=recap;await refresh()}
async function left(){live.value=null;await refresh()}
onMounted(load)
watch(()=>route.fullPath,()=>{void load()})
onBeforeUnmount(()=>{disposed=true;loadVersion++;stopPolling()})
</script>

<template>
  <section class="lesson-page teaching-page">
    <RouterLink class="lesson-back" :to="unit ? {name:'app-course-detail',params:{id:unit.course_id}} : {name:'app-courses'}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 18-6-6 6-6M9 12h11"/></svg>返回课程大纲</RouterLink>
    <p v-if="loading" role="status" class="teaching-muted">正在读取本节内容…</p>
    <p v-if="error" role="alert" class="teaching-error">{{error}} <button class="teaching-text-button" @click="unit?refresh():load()">重新读取</button></p>
    <template v-if="unit && !loading">
      <header v-if="!live" class="lesson-heading"><div><span class="eyebrow">课堂学习</span><h1>{{unit.title}}</h1><p>{{unit.chapter}} · 第 {{unit.order_index}} 小节</p><p v-if="unit.learning.status==='completed'">本节已学完，可查看当时的课堂回放。</p><p v-else-if="unit.learning.status==='in_progress'">继续之前的课堂，不会新建另一堂课。</p></div></header>
      <LiveClassroom v-if="live" :key="live.session_id" :unit="unit" :session="live" @done="ended" @left="left" />
      <template v-else>
        <section v-if="!replaySession" class="lesson-content teaching-panel" aria-label="小节准备与学习"><span class="lesson-content-icon" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M4 5.5c3.2-.9 5.9-.2 8 1.5 2.1-1.7 4.8-2.4 8-1.5v13c-3.2-.9-5.9-.2-8 1.5-2.1-1.7-4.8-2.4-8-1.5v-13Z"/><path d="M12 7v13M7 9l2 .4M15 9l2-.4M7 12l2 .4M15 12l2-.4"/></svg></span><span class="lesson-content-label">本节课堂</span>
          <template v-if="unit.action==='generate_ppt'||unit.action==='retry_ppt'||unit.action==='retry_script'"><h2>{{unit.action==='retry_script'?'PPT 已保留，授课脚本待重试':'准备本节课件'}}</h2><p>使用本节固定教学设计，并读取此刻已保存的相关画像与学习记录。课件和脚本准备完成后，再点击开始上课。</p><button class="teaching-button teaching-button--primary" :disabled="busy" @click="generate()">{{busy?'正在提交…':actionLabels[unit.action]}}</button></template>
          <template v-else-if="waiting"><h2>正在准备课件与授课脚本</h2><div class="teaching-progress" role="status"><p>{{unit.job?.stage_label || unit.job?.stage || '处理中'}} · {{Math.round(unit.job?.percent ?? 0)}}%</p><progress :value="unit.job?.percent ?? 0" max="100"/></div><p class="teaching-muted">生成任务已保存，稍后返回可继续查看。完成后不会自动开始上课。</p></template>
          <template v-else-if="unit.action==='start'||unit.action==='continue'"><h2>课件与授课脚本已准备</h2><p v-if="unit.degraded" class="teaching-muted">本次包含规则降级内容，请结合实际材料核对。</p><button class="teaching-button teaching-button--primary" :disabled="busy" @click="start">{{busy?'正在进入…':actionLabels[unit.action]}}</button></template>
          <template v-else-if="unit.action==='replay'"><h2>本节课堂已完成</h2><button class="teaching-button teaching-button--primary" @click="showReplay">回放这节课</button></template>
          <p v-if="unit.job?.error" class="teaching-error">{{unit.job.error}}</p>
          <div v-if="unit.ppt_url || unit.script_url" class="unit-files"><a v-if="unit.ppt_url" :href="unit.ppt_url" target="_blank" rel="noopener">查看 PPT 文件</a><a v-if="unit.script_url" :href="unit.script_url" target="_blank" rel="noopener">查看授课脚本</a></div>
        </section>
        <section v-if="skipWarning" class="teaching-panel skip-warning" role="alertdialog" aria-labelledby="skip-title"><h2 id="skip-title">前面的内容还未完成</h2><p>跳过前置内容可能影响理解。仍要生成本节课件吗？生成时仍会读取你当前保存的学习资料。</p><div><button class="teaching-button" @click="skipWarning=false">取消</button><button class="teaching-button teaching-button--primary" :disabled="busy" @click="generate(true)">仍然生成</button></div></section>
        <ReplayClassroom v-if="replaySession" :key="replaySession" :session-id="replaySession" />
        <section v-if="report" class="teaching-panel" aria-label="课堂报告"><h2>{{report.completed?'本次课堂报告':'课堂进度已保存'}}</h2><p v-if="report.summary">{{report.summary}}</p><dl class="report-stats"><div><dt>实际学习时长</dt><dd>{{formatClock(report.elapsed_sec)}}</dd></div><div><dt>提问次数</dt><dd>{{report.qa_count ?? '—'}}</dd></div><div v-if="report.topics?.length"><dt>涉及内容</dt><dd>{{report.topics.join('、')}}</dd></div></dl><p class="teaching-muted">{{report.completed?'报告和真实学习记录将用于后续手动准备相关课程；不会自动生成下一节课件。':'本次未计为正常学完，稍后可以继续原课堂。'}}</p></section>
      </template>
    </template>
  </section>
</template>

<style scoped>
.lesson-page { max-width: 1050px; min-height: 60vh; margin-inline: auto; }
.lesson-back { display: inline-flex; align-items: center; gap: 7px; margin-bottom: 24px; color: var(--muted); font-size: 12px; transition: color 140ms ease; }
.lesson-back:hover { color: var(--accent); }
.lesson-back svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.7; }
.lesson-heading { padding: 8px 0 22px; }
.lesson-heading .eyebrow { color: var(--accent); }
.lesson-heading h1 { margin-top: 9px; font-size: clamp(25px, 4vw, 36px); font-weight: 670; letter-spacing: -.035em; line-height: 1.3; }
.lesson-heading p { margin-top: 10px; color: var(--muted); font-size: 12px; }
.lesson-content { display: flex; min-height: 390px; flex-direction: column; align-items: center; justify-content: center; padding: 34px; border: 1px solid var(--border); border-radius: 16px; background: var(--surface); text-align: center; }
.lesson-content-icon { display: grid; width: 58px; height: 58px; place-items: center; border: 1px solid color-mix(in oklch, var(--accent) 20%, var(--border)); border-radius: 18px; background: color-mix(in oklch, var(--accent) 8%, var(--surface)); color: var(--accent); }
.lesson-content-icon svg { width: 27px; height: 27px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.5; }
.lesson-content-label { margin-top: 17px; color: var(--meta); font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em; text-transform: uppercase; }
.lesson-content h2 { margin-top: 8px; font-size: 20px; font-weight: 640; }
.lesson-content p, .lesson-not-found p { max-width: 50ch; margin-top: 9px; color: var(--muted); font-size: 12px; line-height: 1.75; }
.lesson-outline-link { display: inline-flex; align-items: center; justify-content: center; margin-top: 19px; padding: 9px 13px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); color: var(--muted); font-size: 11px; transition: border-color 140ms ease, color 140ms ease; }
.lesson-outline-link:hover { border-color: var(--accent); color: var(--accent); }
.lesson-not-found { display: flex; min-height: 50vh; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
.not-found-mark { display: grid; width: 46px; height: 46px; place-items: center; border-radius: 15px; background: color-mix(in oklch, var(--accent) 9%, var(--surface)); color: var(--accent); font-size: 20px; }
.lesson-not-found h1 { margin-top: 15px; font-size: 21px; }
@media (max-width: 600px) { .lesson-content { min-height: 320px; padding: 24px 18px; } }
.lesson-content .teaching-progress { width: min(100%, 520px); }
.lesson-content .unit-files { justify-content: center; }
</style>
