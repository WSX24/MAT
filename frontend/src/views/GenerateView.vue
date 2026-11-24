<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import AskCard from '../components/AskCard.vue'
import RequirementConfirmCard from '../components/RequirementConfirmCard.vue'
import { errorText, teaching } from '../api/teaching'
import type { BuilderSession } from '../api/teachingTypes'

const route = useRoute()
const router = useRouter()
const session = ref<BuilderSession | null>(null)
const draft = ref('')
const sending = ref(false)
const loading = ref(true)
const error = ref('')
const chatLog = ref<HTMLElement | null>(null)
let disposed = false
let timer:ReturnType<typeof setTimeout> | undefined
const phase = computed(() => session.value?.phase ?? '')
const generating = computed(() => ['generating_outline','generating_course'].includes(phase.value) || ['queued','running'].includes(session.value?.task?.status ?? ''))
const busy = computed(() => sending.value || generating.value || loading.value)
const finished = computed(() => phase.value === 'ready')
const labels:Record<string,string> = {clarifying:'补充课程需求',confirming_requirements:'确认学习需求',generating_outline:'正在生成大纲',editing_outline:'确认课程大纲',generating_course:'正在编排各节教学设计',ready:'课程已保存'}

function stopPolling() { if (timer) clearTimeout(timer); timer = undefined }
function apply(next:BuilderSession) {
  if (disposed) return
  session.value = next
  stopPolling()
  if (generating.value) timer = setTimeout(() => { void refresh() },1200)
  void nextTick(() => { if (chatLog.value) chatLog.value.scrollTop = chatLog.value.scrollHeight })
}
async function refresh() {
  if (!session.value || disposed) return
  try { apply(await teaching.getBuilder(session.value.id)); error.value = '' }
  catch (cause) {
    if (disposed) return
    error.value = errorText(cause)
    if (generating.value) timer = setTimeout(() => { void refresh() },2500)
  }
}
async function send(value=draft.value) {
  const text = value.trim()
  if (!text || busy.value || finished.value) return
  sending.value = true
  error.value = ''
  try {
    const result = session.value ? await teaching.message(session.value,text) : await teaching.createBuilder(text)
    draft.value = ''
    apply(result)
    await router.replace({name:'app-generate',query:{builder:result.id}})
  } catch (cause) { error.value = errorText(cause) }
  finally { sending.value = false }
}
async function confirmRequirements(accepted:boolean,feedback='') {
  if (!session.value || busy.value) return
  sending.value = true
  error.value = ''
  try { apply(await teaching.confirmRequirements(session.value,accepted,feedback)) }
  catch (cause) { error.value = errorText(cause) }
  finally { sending.value = false }
}
async function confirmOutline() {
  if (!session.value || busy.value) return
  sending.value = true
  error.value = ''
  try { apply(await teaching.confirmOutline(session.value)) }
  catch (cause) { error.value = errorText(cause) }
  finally { sending.value = false }
}
function newConversation() {
  if (busy.value) return
  stopPolling(); session.value = null; draft.value = ''; error.value = ''
  void router.replace({name:'app-generate'})
}
onMounted(async () => {
  try {
    const selected = typeof route.query.builder === 'string' ? route.query.builder : ''
    if (selected) apply(await teaching.getBuilder(selected))
    else {
      const result = await teaching.listBuilders()
      const active = result.items.find(item => item.phase !== 'ready')
      if (active) apply(await teaching.getBuilder(active.id))
    }
  } catch (cause) { error.value = errorText(cause) }
  finally { loading.value = false }
})
onBeforeUnmount(() => { disposed = true; stopPolling() })
</script>

<template>
  <section class="generate-workspace" aria-label="生成课堂">
    <header class="conversation-header">
      <button class="new-chat-button" type="button" :disabled="busy" @click="newConversation">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg><span>新对话</span>
      </button>
    </header>
    <p v-if="loading" class="conversation-notice" role="status">正在读取课程规划…</p>
    <p v-if="session?.degraded" class="conversation-notice" role="status">当前使用规则降级模式，请核对课程内容。</p>
    <p v-if="error" class="teaching-error" role="alert">{{error}} <button v-if="session" class="teaching-text-button" @click="refresh">重新读取进度</button></p>
    <div ref="chatLog" class="conversation-scroll" :class="{'conversation-scroll--empty':!session?.messages.length && !session?.outline}" aria-live="polite">
      <div v-if="!session?.messages.length && !session?.outline && !loading" class="welcome-state">
        <span class="welcome-mark" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 3.5 13.8 10l6.7 2-6.7 2-1.8 6.5L10.2 14l-6.7-2 6.7-2L12 3.5Z" /></svg></span>
        <h1>今天想学点什么？</h1><p>告诉我学习主题、目标和时间安排，一起确认课程需求与大纲。</p>
      </div>
      <div v-else class="message-list">
        <article v-for="message in session?.messages ?? []" :key="message.id" class="chat-message" :class="'chat-message--'+message.role">
          <span v-if="message.role!=='user'" class="message-mark" aria-hidden="true">师</span>
          <div class="message-content"><div v-if="message.role!=='user'" class="message-label">课程教师</div><p class="message-text">{{message.text}}</p>
            <AskCard v-if="message.tool?.name==='ask_user_question'" :tool="message.tool" :disabled="busy || finished" @answer="send" />
            <RequirementConfirmCard v-else-if="message.tool?.name==='confirm_course_requirements'" :tool="message.tool" :disabled="busy || phase!=='confirming_requirements'" @accept="confirmRequirements(true)" @reject="confirmRequirements(false,$event)" />
          </div>
        </article>
        <section v-if="session?.outline" class="outline-card teaching-panel" aria-label="课程大纲">
          <div class="outline-heading"><strong>{{session.outline.course_title || session.title || '课程大纲'}}</strong><span>{{session.outline.chapters.length}} 个单元</span></div>
          <p v-if="session.outline.summary" class="conversation-notice">{{session.outline.summary}}</p>
          <ol><li v-for="(chapter,index) in session.outline.chapters" :key="chapter.id || index"><div class="outline-unit-heading"><span class="unit-number">{{String(index+1).padStart(2,'0')}}</span><strong>{{chapter.title}}</strong></div><ol class="outline-lesson-list"><li v-for="(unit,n) in chapter.units" :key="unit.id || n"><span class="lesson-number">{{index+1}}.{{n+1}}</span><span>{{unit.title}}</span></li></ol></li></ol>
          <template v-if="phase==='editing_outline'"><p class="conversation-notice">可继续通过对话调整。确认后，大纲与各节教学设计固定。</p><button class="save-course-button teaching-button--primary" :disabled="busy" @click="confirmOutline">确认大纲并保存课程</button></template>
        </section>
        <section v-if="finished" class="result-card"><strong class="result-heading">课程已保存</strong><p class="conversation-notice">大纲与各节教学设计已固定。请在课程中手动准备需要学习的小节课件。</p><RouterLink class="save-course-button" :to="{name:'app-course-detail',params:{id:session!.course_id}}">查看课程</RouterLink></section>
        <div v-if="generating" class="thinking-indicator" role="status"><span class="message-mark" aria-hidden="true">师</span><span class="thinking-dots"><i/><i/><i/></span><span>{{labels[phase] || '正在处理'}} · {{Math.round(session?.task?.percent ?? 0)}}%</span></div>
        <div v-else-if="['failed','interrupted'].includes(session?.task?.status ?? '')" class="teaching-error"><p>{{session?.task?.error || '本轮处理失败，请重试或继续对话。'}}</p><button v-if="phase==='confirming_requirements'" class="save-course-button" :disabled="busy" @click="confirmRequirements(true)">重试生成课程大纲</button></div>
      </div>
    </div>
    <footer class="composer-area"><div class="composer-box">
      <textarea id="course-message" v-model="draft" rows="2" maxlength="6000" :disabled="busy || finished" :placeholder="phase==='editing_outline'?'想调整哪些章节或内容？通过对话告诉我…':'描述你想学习的主题、目标和时间安排…'" aria-label="描述课程学习目标" @keydown.enter.exact.prevent="send()"/>
      <div class="composer-toolbar"><span class="conversation-notice composer-phase">{{labels[phase] || '规划你的学习课程'}}</span><div class="composer-submit-group"><span class="composer-hint">Enter 发送 · Shift + Enter 换行</span><button class="send-button" type="button" :disabled="busy || finished || !draft.trim()" :aria-label="sending?'正在发送':'发送消息'" @click="send()"><svg v-if="!sending" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5m-7 7 7-7 7 7"/></svg><span v-else class="send-spinner" aria-hidden="true"/></button></div></div>
    </div><p class="composer-disclaimer">先确认需求与大纲，保存课程后再手动准备课件。</p></footer>
  </section>
</template>

<style scoped>
.generate-workspace {
  display: flex;
  width: min(100%, 900px);
  height: calc(100dvh - 142px);
  min-height: 500px;
  flex-direction: column;
  margin-inline: auto;
  color: var(--fg);
}

.conversation-header {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: flex-end;
  gap: 16px;
  padding: 0 0 10px;
}

.message-mark {
  display: grid;
  width: 34px;
  height: 34px;
  flex: none;
  place-items: center;
  border: 1px solid color-mix(in oklch, var(--accent) 25%, var(--border));
  border-radius: 12px;
  background: color-mix(in oklch, var(--accent) 9%, var(--surface));
  color: var(--accent);
  font-size: 14px;
  font-weight: 650;
}
.new-chat-button, .settings-toggle {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  color: var(--muted);
  cursor: pointer;
  transition: border-color 140ms ease, color 140ms ease, background 140ms ease;
}
.new-chat-button { padding: 8px 11px; font: inherit; font-size: 12px; }
.new-chat-button:hover, .settings-toggle:hover { border-color: var(--accent); color: var(--fg); }
.new-chat-button:disabled, .settings-toggle:disabled { cursor: not-allowed; opacity: .5; }
.new-chat-button svg, .settings-toggle svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.7; }

.conversation-scroll { min-height: 0; flex: 1; overflow-y: auto; overscroll-behavior: contain; scrollbar-color: var(--border) transparent; scrollbar-width: thin; }
.conversation-scroll--empty { display: grid; place-items: center; }
.welcome-state { width: min(100%, 590px); padding: 36px 12px 44px; text-align: center; }
.welcome-mark {
  display: inline-grid;
  width: 54px;
  height: 54px;
  place-items: center;
  border: 1px solid color-mix(in oklch, var(--accent) 22%, var(--border));
  border-radius: 19px;
  background: color-mix(in oklch, var(--accent) 8%, var(--surface));
  color: var(--accent);
}
.welcome-mark svg { width: 25px; height: 25px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.5; }
.welcome-state h1 { margin: 17px 0 8px; font-size: clamp(25px, 4vw, 32px); font-weight: 650; letter-spacing: -.035em; }
.welcome-state > p { max-width: 48ch; margin: 0 auto; color: var(--muted); font-size: 14px; line-height: 1.75; }
.message-list { display: flex; flex-direction: column; gap: 28px; padding: 28px 0 36px; }
.chat-message { display: flex; align-items: flex-start; gap: 11px; }
.chat-message--user { justify-content: flex-end; }
.message-content { min-width: 0; max-width: min(100%, 720px); }
.chat-message--assistant .message-content { flex: 1; }
.chat-message--user .message-content { max-width: min(82%, 650px); padding: 12px 16px; border: 1px solid var(--border-soft); border-radius: 18px 18px 5px 18px; background: color-mix(in oklch, var(--surface) 78%, var(--border-soft)); }
.message-mark { width: 29px; height: 29px; border-radius: 10px; font-size: 12px; }
.message-label { margin: 1px 0 8px; color: var(--muted); font-size: 12px; font-weight: 600; }
.message-text { margin: 0; color: var(--fg); font-size: 14px; line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; }
.outline-card, .result-card { margin-top: 15px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface); }
.outline-card { padding: 15px 17px; }
.outline-heading { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--border-soft); }
.outline-heading strong, .result-heading { font-size: 13px; font-weight: 650; }
.outline-heading > span { color: var(--muted); font-size: 11px; }
.outline-card > ol { display: flex; flex-direction: column; gap: 2px; margin: 9px 0 0; padding: 0; list-style: none; }
.outline-card > ol > li { padding: 10px 0; color: var(--muted); font-size: 13px; line-height: 1.55; }
.outline-unit-heading { display: flex; align-items: baseline; gap: 12px; }
.outline-unit-heading strong { color: var(--fg); font-size: 12px; font-weight: 600; }
.outline-lesson-list { display: flex; flex-direction: column; gap: 3px; margin: 6px 0 0 28px; padding: 0; list-style: none; }
.outline-lesson-list li { display: flex; align-items: baseline; gap: 9px; padding: 3px 0; color: var(--muted); font-size: 11px; line-height: 1.5; }
.lesson-number { flex: none; color: var(--meta); font-family: var(--font-mono); font-size: 9px; }
.unit-number { flex: none; color: var(--accent); font-family: var(--font-mono); font-size: 10px; }
.result-card { padding: 14px 15px; }
.file-list { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 11px; }
.file-chip { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; padding: 7px 9px; border: 1px solid var(--border-soft); border-radius: 8px; background: var(--bg); color: var(--muted); font-family: var(--font-mono); font-size: 10px; overflow-wrap: anywhere; }
.file-chip svg { width: 14px; height: 14px; flex: none; fill: none; stroke: var(--accent); stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.5; }
.save-course-button { margin-top: 14px; padding: 8px 12px; border: 0; border-radius: 9px; background: var(--accent); color: white; cursor: pointer; font: inherit; font-size: 12px; font-weight: 600; }
.save-course-button:hover { filter: brightness(.96); }
.saved-message { display: inline-block; margin-top: 13px; color: var(--success); font-size: 12px; }
.thinking-indicator { display: flex; align-items: center; gap: 10px; color: var(--muted); font-size: 12px; }
.thinking-dots { display: flex; gap: 3px; }
.thinking-dots i { width: 5px; height: 5px; border-radius: 50%; background: var(--accent); animation: thinking 1s infinite ease-in-out; }
.thinking-dots i:nth-child(2) { animation-delay: .14s; }
.thinking-dots i:nth-child(3) { animation-delay: .28s; }
@keyframes thinking { 0%, 60%, 100% { opacity: .32; transform: translateY(0); } 30% { opacity: 1; transform: translateY(-3px); } }

.composer-area { position: relative; z-index: 2; flex: none; padding-top: 12px; background: linear-gradient(180deg, color-mix(in oklch, var(--bg) 0%, transparent), var(--bg) 18%); }
.composer-box { padding: 12px 13px 10px; border: 1px solid var(--border); border-radius: 17px; background: var(--surface); box-shadow: 0 8px 28px color-mix(in oklch, var(--fg) 5%, transparent); }
.composer-box:focus-within { border-color: color-mix(in oklch, var(--accent) 48%, var(--border)); box-shadow: 0 0 0 3px color-mix(in oklch, var(--accent) 9%, transparent); }
.composer-box textarea { display: block; width: 100%; min-height: 52px; max-height: 160px; resize: vertical; border: 0; outline: 0; background: transparent; color: var(--fg); font: inherit; font-size: 14px; line-height: 1.6; }
.composer-box textarea::placeholder { color: var(--meta); }
.composer-box textarea:disabled { opacity: .65; }
.composer-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-top: 8px; }
.settings-toggle { min-width: 0; padding: 7px 9px; font: inherit; font-size: 11px; }
.settings-toggle[aria-expanded="true"] { border-color: color-mix(in oklch, var(--accent) 42%, var(--border)); color: var(--accent); }
.selected-model { overflow: hidden; max-width: 120px; padding-left: 7px; border-left: 1px solid var(--border); color: var(--meta); text-overflow: ellipsis; white-space: nowrap; }
.composer-submit-group { display: flex; align-items: center; gap: 12px; }
.composer-hint, .composer-disclaimer { color: var(--meta); font-size: 10px; }
.send-button { display: grid; width: 34px; height: 34px; flex: none; place-items: center; border: 0; border-radius: 11px; background: var(--accent); color: #fff; cursor: pointer; transition: opacity 120ms ease, transform 120ms ease; }
.send-button:hover:not(:disabled) { transform: translateY(-1px); }
.send-button:disabled { cursor: not-allowed; opacity: .38; }
.send-button svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.8; }
.send-spinner { width: 15px; height: 15px; border: 2px solid rgb(255 255 255 / 38%); border-top-color: #fff; border-radius: 50%; animation: spin .75s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.composer-disclaimer { margin: 8px 0 0; text-align: center; }

.settings-panel { margin-bottom: 10px; padding: 15px 16px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface); box-shadow: 0 8px 28px color-mix(in oklch, var(--fg) 5%, transparent); }
.settings-panel-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.settings-panel-header strong { font-size: 12px; }
.settings-panel-header span { color: var(--meta); font-size: 10px; }
.setting-row { display: grid; grid-template-columns: 78px minmax(0, 1fr); gap: 12px; align-items: center; padding: 8px 0; }
.setting-row + .setting-row { border-top: 1px solid var(--border-soft); }
.setting-name { color: var(--muted); font-size: 11px; }
.setting-choices { display: flex; flex-wrap: wrap; gap: 7px; }
.setting-choice { padding: 6px 9px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--muted); cursor: pointer; font: inherit; font-size: 10px; transition: border-color 140ms ease, color 140ms ease; }
.setting-choice:hover:not(:disabled) { border-color: var(--accent); color: var(--fg); }
.setting-choice[aria-pressed="true"] { border-color: color-mix(in oklch, var(--accent) 55%, var(--border)); background: color-mix(in oklch, var(--accent) 7%, var(--surface)); color: var(--accent); }
.setting-choice:disabled { cursor: not-allowed; opacity: .55; }

@media (max-width: 760px) {
  .generate-workspace { height: calc(100dvh - 128px); min-height: 470px; }
  .conversation-header { padding-bottom: 12px; }
  .conversation-identity > div > span { max-width: 48vw; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .welcome-state { padding-inline: 2px; }
  .message-list { gap: 22px; padding-top: 20px; }
  .chat-message--user .message-content { max-width: 90%; }
  .composer-hint { display: none; }
  .setting-row { grid-template-columns: 65px minmax(0, 1fr); gap: 8px; }
}

@media (max-height: 720px) and (min-width: 761px) {
  .generate-workspace { height: calc(100dvh - 120px); min-height: 420px; }
  .welcome-state { padding-block: 16px 20px; }
}
.conversation-notice { margin-top: 8px; color: var(--muted); font-size: 12px; line-height: 1.8; }
.composer-phase { margin: 0; font-size: 11px; }
.result-card { padding: 17px; }
.outline-card .save-course-button { margin-top: 12px; }
</style>
