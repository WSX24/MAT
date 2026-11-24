import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import TranscriptLog from '../src/features/classroom/TranscriptLog.vue'
import LiveClassroom from '../src/features/classroom/LiveClassroom.vue'
import { openClassroomTransport } from '../src/features/classroom/transport'
import type { UnitView } from '../src/api/teachingTypes'

vi.mock('../src/features/classroom/transport', () => ({ openClassroomTransport: vi.fn() }))

let wrapper: VueWrapper | undefined
afterEach(() => { wrapper?.unmount(); wrapper = undefined; vi.unstubAllGlobals(); vi.clearAllMocks() })

// jsdom has no layout. Supply browser-like dimensions and a clamped scrollTop
// while exercising the real component, Vue DOM updates and scroll events.
function scrollMetrics(element: HTMLElement) {
  let top = 0
  const height = () => Math.max(200, element.querySelectorAll('p').length * 100)
  const setTop = vi.fn((value: number) => { top = Math.max(0, Math.min(value, height() - 200)) })
  Object.defineProperties(element, {
    scrollHeight: { configurable: true, get: height },
    clientHeight: { configurable: true, get: () => 200 },
    scrollTop: { configurable: true, get: () => top, set: setTop },
  })
  return { setTop, bottom: () => height() - 200 }
}
const entry = (id: number, text = `讲解 ${id}`) => ({ id, who: 'teacher', text })

describe('classroom transcript follows new content', () => {
  it('scrolls after new text is rendered, including updates to the last message', async () => {
    wrapper = mount(TranscriptLog, { props: { entries: [] } })
    const log = wrapper.get('[role="log"]')
    const metrics = scrollMetrics(log.element as HTMLElement)
    await wrapper.setProps({ entries: [entry(1), entry(2), entry(3)] })
    expect(log.findAll('p')).toHaveLength(3)
    expect(log.element.scrollTop).toBe(metrics.bottom())
    const writes = metrics.setTop.mock.calls.length
    await wrapper.setProps({ entries: [entry(1), entry(2), entry(3, '继续补充新的讲解')] })
    expect(log.text()).toContain('继续补充新的讲解')
    expect(metrics.setTop.mock.calls.length).toBeGreaterThan(writes)
  })

  it('preserves reading position when scrolled up and resumes following on request', async () => {
    wrapper = mount(TranscriptLog, { props: { entries: [] } })
    const log = wrapper.get('[role="log"]')
    const metrics = scrollMetrics(log.element as HTMLElement)
    const entries = Array.from({ length: 8 }, (_, i) => entry(i))
    await wrapper.setProps({ entries })
    log.element.scrollTop = 100
    await log.trigger('scroll')
    await wrapper.setProps({ entries: [...entries, entry(8)] })
    expect(log.element.scrollTop).toBe(100)
    await wrapper.get('button').trigger('click')
    expect(log.element.scrollTop).toBe(metrics.bottom())
    expect(wrapper.find('button').exists()).toBe(false)
    await wrapper.setProps({ entries: [...entries, entry(8), entry(9)] })
    expect(log.element.scrollTop).toBe(metrics.bottom())
    // Manually returning to the bottom also enables following again.
    log.element.scrollTop = 0
    await log.trigger('scroll')
    log.element.scrollTop = log.element.scrollHeight
    await log.trigger('scroll')
    await wrapper.setProps({ entries: [...entries, entry(8), entry(9), entry(10)] })
    expect(log.element.scrollTop).toBe(metrics.bottom())
  })

  it('follows actual classroom frames after the 240-entry history cap is reached', async () => {
    vi.stubGlobal('Audio', class { preload = ''; src = ''; pause() {} play() { return Promise.resolve() } })
    vi.mocked(openClassroomTransport).mockReturnValue({ send: vi.fn(), close: vi.fn() })
    const unit: UnitView = {
      id: 'unit', course_id: 'course', chapter: '化学', title: '氯气与水', order_index: 1,
      preparation: { ppt_status: 'ready', script_status: 'ready' },
      learning: { status: 'in_progress' }, action: 'continue',
    }
    wrapper = mount(LiveClassroom, {
      props: { unit, session: { session_id: 'session', resumed: true, position: { slide: 0, unit_index: 0 } } },
      global: { stubs: { SlideView: true } },
    })
    const log = wrapper.get('[role="log"]')
    const metrics = scrollMetrics(log.element as HTMLElement)
    const handlers = vi.mocked(openClassroomTransport).mock.calls[0]![1]
    for (let i = 0; i < 240; i++) handlers.onFrame({ kind: 'transcript', text: `讲解 ${i}` })
    await flushPromises()
    expect(log.findAll('p')).toHaveLength(240)
    expect(log.element.scrollTop).toBe(metrics.bottom())
    const writes = metrics.setTop.mock.calls.length
    handlers.onFrame({ kind: 'transcript', text: '最新的老师讲解' })
    await flushPromises()
    expect(log.findAll('p')).toHaveLength(240)
    expect(log.findAll('p').at(-1)!.text()).toBe('老师最新的老师讲解')
    expect(metrics.setTop.mock.calls.length).toBeGreaterThan(writes)
    expect(log.element.scrollTop).toBe(metrics.bottom())
  })
})
