<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

const props = defineProps<{
  entries: ReadonlyArray<{ id?: number | string; who: string; text: string }>
}>()
const viewport = ref<HTMLElement | null>(null)
const following = ref(true)
const unread = ref(false)

function scrollToLatest() {
  const element = viewport.value
  if (!element) return
  element.scrollTop = element.scrollHeight
  following.value = true
  unread.value = false
}

function onScroll() {
  const element = viewport.value
  if (!element) return
  following.value = element.scrollHeight - element.clientHeight - element.scrollTop <= 48
  if (following.value) unread.value = false
}

// Watch the last message as well as the count: live history is capped at 240
// entries, so its length stops changing even while new messages arrive.
watch(
  [
    () => props.entries.length,
    () => props.entries.at(-1)?.id,
    () => props.entries.at(-1)?.who,
    () => props.entries.at(-1)?.text,
  ],
  () => {
    if (following.value) scrollToLatest()
    else unread.value = true
  },
  { flush: 'post' },
)
onMounted(scrollToLatest)

function speaker(who: string) {
  return who === 'me' ? '你' : who === 'system' ? '提示' : who === 'teacher' ? '老师' : who
}
</script>

<template>
  <div>
    <div ref="viewport" class="live-transcript-list" role="log" aria-label="课堂文字记录" aria-live="polite" tabindex="0" @scroll="onScroll">
      <p v-for="(entry, index) in entries" :key="entry.id ?? index"><strong>{{ speaker(entry.who) }}</strong>{{ entry.text }}</p>
    </div>
    <button v-if="unread" class="teaching-text-button transcript-latest" @click="scrollToLatest">有新内容，回到最新 ↓</button>
  </div>
</template>

<style scoped>
.transcript-latest { display: block; margin: 8px auto 0; }
</style>
