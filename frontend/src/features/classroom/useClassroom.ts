import { onBeforeUnmount, onMounted, reactive } from 'vue'
import type { ClientFrame, ServerFrame } from './protocol'
import type { Recap, SessionPosition } from '../../api/teachingTypes'
import type { DeckSlide } from '../deck/types'
import { openClassroomTransport } from './transport'
import type { ClassroomTransport, TransportStatus } from './transport'

export type Rate = 0.8 | 1 | 1.2
export type Who = 'teacher' | 'me' | 'system'

export interface TranscriptEntry {
  id: number
  who: Who
  text: string
}

export interface ClassroomSnapshot {
  status: TransportStatus | 'idle'
  phase: string
  paused: boolean
  slide: DeckSlide | null
  slideIndex: number
  slideCount: number
  /** 本页要先藏起来、等 step/reveal 才出现的 id（page.reveal） */
  hidden: string[]
  /** 已经讲出来（step/reveal 过）的 id */
  revealed: string[]
  /** 当前这句指向的锚点（段落/形状 id）；null = 这句不指任何地方 */
  anchor: string | null
  position: SessionPosition | null
  authorName: string | null
  comprehension: number | null
  transcript: TranscriptEntry[]
  caption: string
  rate: Rate
  /** 讲解音量 0~1（只作用于本机的 audio 元素，不改变服务端合成）。 */
  volume: number
  recap: Recap | null
  autoplayBlocked: boolean
  retries: number
  connectionError: string
}

const INITIAL: ClassroomSnapshot = {
  status: 'idle',
  phase: 'connecting',
  paused: false,
  slide: null,
  slideIndex: 0,
  slideCount: 0,
  hidden: [],
  revealed: [],
  anchor: null,
  position: null,
  authorName: null,
  comprehension: null,
  transcript: [],
  caption: '',
  rate: 1,
  volume: 1,
  recap: null,
  autoplayBlocked: false,
  retries: 0,
  connectionError: '',
}

const MAX_TRANSCRIPT = 240

export function useClassroom(options: {
  sessionId: string
  startSlide: number
  onRecap?: (recap: Recap) => void
}): {
  state: ClassroomSnapshot
  control: (cmd: 'pause' | 'resume' | 'next' | 'prev' | 'finish') => void
  setRate: (value: Rate) => void
  setVolume: (value: number) => void
  ask: (text: string) => void
  retryAudio: () => void
} {
  const { sessionId, startSlide } = options
  const state = reactive<ClassroomSnapshot>({ ...INITIAL, transcript: [] })

  let transport: ClassroomTransport | null = null
  let audio: HTMLAudioElement | null = null
  let entryId = 0
  let pendingAudioSeq: number | null = null

  const send = (frame: ClientFrame) => {
    transport?.send(frame)
  }

  const appendEntry = (who: Who, text: string) => {
    const trimmed = text.trim()
    if (!trimmed) return
    entryId += 1
    const entry: TranscriptEntry = { id: entryId, who, text: trimmed }
    const last = state.transcript[state.transcript.length - 1]
    if (last && last.text === entry.text && last.who === entry.who) return
    state.transcript = [...state.transcript, entry].slice(-MAX_TRANSCRIPT)
  }

  /**
   * 这一句要动课件：先按 ops 揭示/高亮，再按 marker 把光标落过去。
   *
   * 为什么把 ops 也在这里做：`page.reveal` 只说明"哪些元素该藏"，真正让它们出现
   * 得靠逐句的 reveal/step。旧原型在 index.html 里就是这三行（highlight/applyOps/marker），
   * 换到 Vue 之后整段丢了 —— 学生看到的就是"课件一直整页摊着、没人指"。
   */
  const applySegment = (frame: Extract<ServerFrame, { kind: 'segment_start' }>) => {
    const revealed = new Set(state.revealed)
    let anchor: string | null = null
    let anchored = false

    for (const op of frame.ops ?? []) {
      const targets = op.targets?.length ? op.targets : op.target ? [op.target] : []
      switch (op.op) {
        case 'reveal':
        case 'step':
          for (const id of targets) revealed.add(id)
          break
        case 'hide':
          for (const id of targets) revealed.delete(id)
          break
        case 'highlight':
        case 'focus':
        case 'point':
          if (targets.length) {
            anchor = targets[0]
            anchored = true
          }
          break
        case 'unfocus':
        case 'clear':
          anchor = null
          anchored = true
          break
        default:
          break
      }
    }

    if (frame.marker?.element_id) {
      anchor = frame.marker.element_id
      anchored = true
    }

    state.revealed = [...revealed]
    // 这一句既没有 marker 也没有指点的 op：光标收起来。留着上一句的落点，
    // 学生会以为老师还在讲刚才那一行。
    state.anchor = anchored ? anchor : null
  }

  const handleFrame = (frame: ServerFrame) => {
    switch (frame.kind) {
      case 'hello': {
        const unit = typeof frame.unit === 'object' ? frame.unit : undefined
        state.authorName = unit?.title ?? state.authorName
        state.position = frame.position ?? state.position
        break
      }
      case 'page':
        state.caption = ''
        state.slide = frame.slide ? { ...frame.slide, media_base: frame.media_base ?? frame.slide.media_base } : null
        state.slideIndex = frame.slide_index ?? frame.slide?.index ?? state.slideIndex
        state.slideCount = frame.slide_count ?? state.slideCount
        state.hidden = [...(frame.slide?.reveal ?? [])]
        state.revealed = []
        state.anchor = null
        break
      case 'segment_start':
        state.caption = frame.text
        state.phase = 'playing'
        state.paused = false
        applySegment(frame)
        break
      case 'segment_end':
        // The runner queues audio before this frame and only then waits for
        // speech_done. Keep the sentence visible while its audio is playing.
        appendEntry('teacher', frame.text)
        break
      case 'audio': {
        const element = audio
        const src = frame.url || (frame.b64 ? `data:${frame.mime || 'audio/mpeg'};base64,${frame.b64}` : '')
        if (!element || !src) break
        element.src = src
        // The server already synthesizes this clip at the selected teaching
        // rate. Applying it again in the browser would double the speed change.
        element.playbackRate = 1
        pendingAudioSeq = frame.seq
        element.play().then(
          () => {
            state.autoplayBlocked = false
          },
          () => {
            state.autoplayBlocked = true
          },
        )
        break
      }
      case 'transcript':
        appendEntry(frame.speaker === '你' || frame.speaker === 'student' ? 'me' : 'teacher', frame.text)
        break
      case 'state':
        state.phase = frame.phase ?? state.phase
        state.paused = frame.phase === 'paused' ? true : frame.phase === 'playing' ? false : state.paused
        state.comprehension = frame.comprehension ?? state.comprehension
        state.position = frame.position ?? state.position
        state.slideIndex = frame.position?.slide ?? state.slideIndex
        break
      case 'notify':
        appendEntry('system', frame.text)
        break
      case 'recap':
        if (frame.recap) {
          state.caption = ''
          state.recap = frame.recap ?? null
          state.phase = 'ended'
          options.onRecap?.(frame.recap)
        }
        break
      default:
        break
    }
  }

  onMounted(() => {
    /* ---------------------------------------------------------------- 音频 */
    const element = new Audio()
    element.preload = 'auto'
    // 音量只作用于本机播放：服务端合成的音频是同一份，调小只影响这一台设备
    element.volume = state.volume
    audio = element
    element.onended = () => {
      const seq = pendingAudioSeq
      pendingAudioSeq = null
      if (seq != null) transport?.send({ t: 'speech_done', seq })
    }

    /* ---------------------------------------------------------------- 连接 */
    transport = openClassroomTransport(
      sessionId,
      {
        onFrame: handleFrame,
        onStatus: (status, detail) => {
          state.status = status
          state.connectionError = detail ?? ''
          if (status === 'open' && state.phase === 'connecting') state.phase = 'playing'
          state.retries = status === 'closed' ? state.retries + 1 : status === 'open' ? 0 : state.retries
        },
      },
      { startSlide },
    )
  })

  onBeforeUnmount(() => {
    if (audio) {
      audio.onended = null
      audio.pause()
      audio.src = ''
      audio = null
    }
    transport?.close()
    transport = null
  })

  /* ---------------------------------------------------------------- 动作 */
  const control = (cmd: 'pause' | 'resume' | 'next' | 'prev' | 'finish') => {
    if (cmd === 'pause') {
      audio?.pause()
      state.paused = true
      state.phase = 'paused'
    }
    if (cmd === 'resume') {
      audio?.play().catch(() => undefined)
      state.paused = false
      state.phase = 'playing'
    }
    if (cmd === 'next' || cmd === 'prev') {
      state.paused = false
      state.caption = ''
    }
    if (cmd === 'finish') {
      audio?.pause()
    }
    send({ t: 'cmd', cmd })
  }

  const setRate = (value: Rate) => {
    state.rate = value
    send({ t: 'rate', value })
  }

  /** 音量 0~1：clamp 在本机做，服务端不参与（它只按语速合成音频）。 */
  const setVolume = (value: number) => {
    const next = Math.min(1, Math.max(0, Number.isFinite(value) ? value : 1))
    state.volume = next
    if (audio) audio.volume = next
  }

  const ask = (text: string) => {
    const question = text.trim()
    if (!question) return
    appendEntry('me', question)
    send({ t: 'input', text: question })
  }

  const retryAudio = () => {
    const element = audio
    if (!element || !element.src) return
    element.play().then(
      () => {
        state.autoplayBlocked = false
      },
      () => {
        state.autoplayBlocked = true
      },
    )
  }

  return { state, control, setRate, setVolume, ask, retryAudio }
}
