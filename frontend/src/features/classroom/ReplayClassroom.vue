<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { errorText, formatClock, teaching } from '../../api/teaching'
import type { ReplayEvent } from '../../api/teachingTypes'
import SlideView from '../deck/SlideView.vue'
import TranscriptLog from './TranscriptLog.vue'
import { applyReplayEvent, emptyReplay, replayAt, type ReplaySnapshot } from './replayState'
const props=defineProps<{sessionId:string}>()
const loading=ref(true)
const error=ref('')
const loaded=ref(0)
const events=shallowRef<ReplayEvent[]>([])
const snapshot=shallowRef<ReplaySnapshot>(emptyReplay())
const cursor=ref(0)
const duration=ref(0)
const playing=ref(false)
const rate=ref(1)
const soundBlocked=ref(false)
let disposed=false
let timer:ReturnType<typeof setInterval>|undefined
let audio:HTMLAudioElement|null=null
let audioOffset=-1
let index=0
let lastTick=0
const total=computed(()=>Math.max(duration.value,events.value.at(-1)?.offset_ms ?? 0))
function pause(){playing.value=false;if(timer)clearInterval(timer);timer=undefined;audio?.pause()}
function syncAudio(force=false){
  const current=snapshot.value.audio
  if(!audio||!current||!playing.value)return
  if(!force&&audioOffset===current.offset_ms)return
  const source=current.frame.url || (current.frame.b64 ? `data:${current.frame.mime || 'audio/mpeg'};base64,${current.frame.b64}` : '')
  if(!source)return
  audio.src=source;audioOffset=current.offset_ms;audio.playbackRate=rate.value
  audio.currentTime=Math.max(0,(cursor.value-current.offset_ms)/1000)
  void audio.play().then(()=>{soundBlocked.value=false},()=>{soundBlocked.value=true})
}
function seek(value:number){cursor.value=Math.min(total.value,Math.max(0,value));snapshot.value=replayAt(events.value,cursor.value);index=events.value.findIndex(e=>e.offset_ms>cursor.value);if(index<0)index=events.value.length;audio?.pause();audioOffset=-1;if(playing.value)syncAudio(true)}
function play(){
  if(!events.value.length)return
  if(cursor.value>=total.value)seek(0)
  playing.value=true;lastTick=performance.now();syncAudio(true)
  timer=setInterval(()=>{
    const now=performance.now();cursor.value=Math.min(total.value,cursor.value+(now-lastTick)*rate.value);lastTick=now
    const next={...snapshot.value,transcript:[...snapshot.value.transcript],revealed:[...snapshot.value.revealed]}
    while(index<events.value.length&&events.value[index]!.offset_ms<=cursor.value){applyReplayEvent(next,events.value[index]!);index++}
    snapshot.value=next;syncAudio();if(cursor.value>=total.value)pause()
  },50)
}
function changeRate(event:Event){rate.value=Number((event.target as HTMLSelectElement).value);if(audio)audio.playbackRate=rate.value}
async function load(){
  pause();loading.value=true;error.value='';loaded.value=0
  const result:ReplayEvent[]=[];const seen=new Set<number>();let after=0
  try{
    while(!disposed){
      const page=await teaching.replay(props.sessionId,after)
      if(disposed)return
      for(const event of page.events){if(!seen.has(event.seq)){seen.add(event.seq);result.push(event)}}
      loaded.value=result.length;duration.value=page.duration_sec*1000
      if(page.next_cursor==null)break
      if(page.next_cursor<=after)throw new Error('回放分页进度异常，请重新读取。')
      after=page.next_cursor
    }
    if(!result.length)throw new Error('这次课堂没有可用的历史回放记录。')
    events.value=result.sort((a,b)=>a.seq-b.seq);seek(0)
  }catch(cause){if(!disposed)error.value=errorText(cause)}finally{loading.value=false}
}
onMounted(()=>{audio=new Audio();audio.preload='metadata';void load()})
onBeforeUnmount(()=>{disposed=true;pause();if(audio){audio.src='';audio=null}})
</script>
<template>
  <section class="replay-classroom" aria-label="历史课堂回放">
    <p class="teaching-muted">历史回放 · 按当时实际讲解和互动记录播放，不能提出新问题。</p>
    <p v-if="loading" role="status">正在读取完整回放，已加载 {{loaded}} 条记录…</p>
    <p v-else-if="error" class="teaching-error" role="alert">{{error}} <button class="teaching-button" @click="load">重试</button></p>
    <template v-else><div class="live-layout"><div><div class="live-stage"><SlideView v-if="snapshot.slide" :slide="snapshot.slide" :anchor="snapshot.anchor" :hidden="snapshot.hidden" :revealed="snapshot.revealed"/><p v-else>回放开始后将在此展示原课件。</p></div><p class="live-caption">{{snapshot.caption || '历史字幕与提问显示在右侧。'}}</p><div class="live-controls"><button class="teaching-button" @click="playing?pause():play()">{{playing?'暂停回放':'播放回放'}}</button><label>倍速<select :value="rate" @change="changeRate"><option :value=".5">0.5×</option><option :value="1">1×</option><option :value="1.5">1.5×</option><option :value="2">2×</option></select></label><span class="teaching-muted">{{formatClock(cursor/1000)}} / {{formatClock(total/1000)}}</span></div><label class="replay-position">回放进度<input aria-label="回放进度" type="range" min="0" :max="total" step="100" :value="cursor" @input="seek(Number(($event.target as HTMLInputElement).value))"></label><p v-if="soundBlocked" class="teaching-muted">浏览器暂停了声音。<button class="teaching-text-button" @click="syncAudio(true)">播放声音</button></p></div><aside class="live-transcript"><h3>当时的课堂记录</h3><TranscriptLog :entries="snapshot.transcript"/></aside></div></template>
  </section>
</template>
