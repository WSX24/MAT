<script setup lang="ts">
import { computed, ref } from 'vue'
import { errorText, teaching } from '../../api/teaching'
import type { Recap, SessionCreated, UnitView } from '../../api/teachingTypes'
import SlideView from '../deck/SlideView.vue'
import TranscriptLog from './TranscriptLog.vue'
import { useClassroom, type Rate } from './useClassroom'
const props=defineProps<{unit:UnitView;session:SessionCreated}>()
const emit=defineEmits<{done:[recap:Recap];left:[]}>()
const classroom=useClassroom({sessionId:props.session.session_id,startSlide:props.session.position.slide,onRecap:recap=>emit('done',recap)})
const state=classroom.state
const draft=ref('')
const finishing=ref(false)
const error=ref('')
const presenting=ref(false)
const connected=computed(()=>state.status==='open')
const phase=computed(()=>state.paused?'已暂停':connected.value?'授课中':'连接中')
function ask(){const text=draft.value.trim();if(!text||!connected.value)return;classroom.ask(text);draft.value=''}
async function leave(){
  if(finishing.value)return
  finishing.value=true;error.value=''
  try{await teaching.end(props.session.session_id);emit('left')}
  catch(cause){error.value=errorText(cause);finishing.value=false}
}
</script>
<template>
  <section class="live-classroom" :class="{'live-classroom--presenting':presenting}" aria-label="实时课堂">
    <header class="live-heading"><div><h2>{{unit.title}}</h2><p class="teaching-muted">{{phase}} · 第 {{state.slideIndex+1}} / {{state.slideCount || '—'}} 页</p></div><button class="teaching-button" :aria-pressed="presenting" @click="presenting=!presenting">{{presenting?'退出演示':'铺满演示'}}</button></header>
    <p v-if="!connected" role="status" class="teaching-muted">{{state.connectionError || '正在连接课堂，断线后会尝试从当前位置恢复…'}}</p>
    <p v-if="error" role="alert" class="teaching-error">{{error}}</p>
    <div class="live-layout"><div><div class="live-stage"><SlideView v-if="state.slide" :slide="state.slide" :anchor="state.anchor" :hidden="state.hidden" :revealed="state.revealed"/><p v-else class="teaching-muted">正在读取课堂课件…</p></div><p class="live-caption" aria-live="polite">{{state.caption || '讲解字幕会在这里显示。'}}</p>
      <div class="live-controls" role="toolbar" aria-label="课堂控制"><button class="teaching-button" :disabled="!connected" @click="classroom.control(state.paused?'resume':'pause')">{{state.paused?'继续':'暂停'}}</button><button class="teaching-button" :disabled="!connected || state.slideIndex<=0" @click="classroom.control('prev')">上一页</button><button class="teaching-button" :disabled="!connected || state.slideIndex>=state.slideCount-1" @click="classroom.control('next')">下一页</button><label>语速<select :value="state.rate" :disabled="!connected" @change="classroom.setRate(Number(($event.target as HTMLSelectElement).value) as Rate)"><option :value=".8">0.8×</option><option :value="1">1×</option><option :value="1.2">1.2×</option></select></label><label>音量<input type="range" min="0" max="1" step=".1" :value="state.volume" @input="classroom.setVolume(Number(($event.target as HTMLInputElement).value))"></label><button class="teaching-button" :disabled="finishing" @click="leave">{{finishing?'保存中…':'保存并离开'}}</button></div>
      <p v-if="state.autoplayBlocked" class="teaching-muted">浏览器暂停了声音播放。<button class="teaching-text-button" @click="classroom.retryAudio">播放声音</button></p>
    </div><aside class="live-transcript"><h3>课堂记录与提问</h3><TranscriptLog :entries="state.transcript"/><form class="classroom-ask" @submit.prevent="ask"><label class="sr-only" for="classroom-question">向老师提问</label><textarea id="classroom-question" v-model="draft" rows="3" maxlength="2000" :disabled="!connected" placeholder="有疑问可以在这里提出，老师会在当前讲解段结束后回答。"/><button class="teaching-button teaching-button--primary" :disabled="!connected || !draft.trim()">提交问题</button></form></aside></div>
  </section>
</template>
