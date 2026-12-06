import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '../src/api/client'
import { teaching } from '../src/api/teaching'
import type { ReplayEvent, UnitView } from '../src/api/teachingTypes'
import LessonLearningView from '../src/views/LessonLearningView.vue'
import GenerateView from '../src/views/GenerateView.vue'
import ReplayClassroom from '../src/features/classroom/ReplayClassroom.vue'
import { replayAt } from '../src/features/classroom/replayState'
import MyProfileView from '../src/views/MyProfileView.vue'
import { fetchProfile } from '../src/api/profiles'
import { emptyProfile } from '../src/data/studentProfile'
import LiveClassroom from '../src/features/classroom/LiveClassroom.vue'
import { openClassroomTransport } from '../src/features/classroom/transport'
import { parseServerFrame } from '../src/features/classroom/protocol'
import CoursesView from '../src/views/CoursesView.vue'
import CourseDetailView from '../src/views/CourseDetailView.vue'
import type { CourseDetail } from '../src/api/teachingTypes'

vi.mock('../src/api/teaching', async importOriginal => {
  const original = await importOriginal<typeof import('../src/api/teaching')>()
  return { ...original, teaching: Object.fromEntries(Object.keys(original.teaching).map(key => [key, vi.fn()])) }
})
vi.mock('../src/api/profiles', () => ({fetchProfile:vi.fn()}))
vi.mock('../src/features/classroom/transport', () => ({openClassroomTransport:vi.fn()}))

let wrapper: VueWrapper | undefined
const unit: UnitView = {
  id: 'unit-2', course_id: 'course-1', chapter: '第一章', title: '平抛运动', order_index: 2,
  preparation: { ppt_status: 'missing', script_status: 'missing' },
  learning: { status: 'not_started' }, action: 'generate_ppt',
}

async function open(component: typeof LessonLearningView | typeof GenerateView | typeof CoursesView | typeof CourseDetailView, path = '/units/unit-2') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/units/:unitId', name: 'app-unit', component: LessonLearningView },
    { path: '/generate', name: 'app-generate', component: GenerateView },
    { path: '/courses/:id', name: 'app-course-detail', component: { template: '<p>course</p>' } },
    { path: '/courses', name: 'app-courses', component: { template: '<p>courses</p>' } },
  ] })
  await router.push(path)
  await router.isReady()
  wrapper = mount(component, { global: { plugins: [router], stubs: {
    LiveClassroom: { template: '<p data-live>live</p>' },
    ReplayClassroom: { template: '<p data-replay>replay</p>' },
  } } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(teaching.unit).mockResolvedValue(structuredClone(unit))
})

describe('original course presentation with owned backend data', () => {
  const chemistry: CourseDetail = {
    id:'owned-chemistry',title:'有机化学入门',subject:'化学',stage:'高中',goal:'认识有机物结构与反应',created_at:'2026-11-22T12:00:00Z',
    outline:{course_title:'有机化学入门',summary:'从结构出发理解有机反应',weeks:8,student_level:'基础',chapters:[{id:'chapter-1',title:'有机物结构',units:[{title:'同分异构现象'}]}]},
    chapters:[{id:'chapter-1',title:'有机物结构',units:[{...unit,id:'chem-1',course_id:'owned-chemistry',chapter:'有机物结构',title:'同分异构现象',order_index:1}]}],
    units:[{...unit,id:'chem-1',course_id:'owned-chemistry',chapter:'有机物结构',title:'同分异构现象',order_index:1}],
  }

  it('restores book covers and cycle filters using only actual API courses and their outlines', async () => {
    vi.mocked(teaching.courses).mockResolvedValue({items:[chemistry,{
      id:'owned-geography',title:'地理考前复习',subject:'地理',goal:'复习大气运动',created_at:'2026-11-23T12:00:00Z',
      outline:{weeks:1,chapters:[{title:'大气',units:[{title:'三圈环流'}]}]},
    }]})
    await open(CoursesView,'/courses')
    expect(teaching.courses).toHaveBeenCalledOnce()
    expect(wrapper!.findAll('.classroom-card')).toHaveLength(2)
    expect(wrapper!.findAll('.cover-illustration')).toHaveLength(2)
    expect(wrapper!.get('.library-overview').text()).toContain('已保存 2 门课堂')
    expect(wrapper!.get('.classroom-card').attributes('href')).toBe('/courses/owned-chemistry')
    const filters=wrapper!.findAll('.filter-chip')
    await filters[1]!.trigger('click')
    expect(wrapper!.findAll('.classroom-card')).toHaveLength(1)
    expect(wrapper!.get('.classroom-card').text()).toContain('有机化学入门')
    await filters[2]!.trigger('click')
    expect(wrapper!.get('.classroom-card').text()).toContain('地理考前复习')
    await filters[0]!.trigger('click')
    await wrapper!.get('input[type="search"]').setValue('同分异构')
    expect(wrapper!.findAll('.classroom-card')).toHaveLength(1)
    expect(wrapper!.get('.classroom-card').text()).toContain('有机化学入门')
  })

  it('restores hero, overview, goals, outline and sidebar while routing each real lesson to its correct action', async () => {
    const first=chemistry.units[0]!
    const second={...first,id:'chem-2',title:'烷烃与烯烃',order_index:2,preparation:{ppt_status:'ready',script_status:'ready'},learning:{status:'in_progress' as const,session_id:'chem-session'},action:'continue' as const}
    const third={...first,id:'chem-3',title:'复习课堂',order_index:3,preparation:{ppt_status:'ready',script_status:'ready'},learning:{status:'completed' as const,session_id:'chem-finished'},action:'replay' as const}
    vi.mocked(teaching.course).mockResolvedValue({...chemistry,chapters:[{title:'有机物结构',units:[first,second,third]}],units:[first,second,third]})
    await open(CourseDetailView,'/courses/owned-chemistry')
    expect(teaching.course).toHaveBeenCalledWith('owned-chemistry')
    expect(wrapper!.get('.detail-hero h1').text()).toBe('有机化学入门')
    expect(wrapper!.get('.overview-copy').text()).toBe('从结构出发理解有机反应')
    expect(wrapper!.get('.goal-section').text()).toContain('认识有机物结构与反应')
    expect(wrapper!.get('.course-info-card').text()).toContain('长期计划 · 8 周')
    expect(wrapper!.get('.course-info-card').text()).toContain('基础')
    expect(wrapper!.get('.outline-count').text()).toContain('1 个单元 · 3 个小节')
    const lessons=wrapper!.findAll('.lesson-entry')
    expect(lessons.map(lesson=>lesson.attributes('href'))).toEqual(['/units/chem-1','/units/chem-2','/units/chem-3'])
    expect(lessons.map(lesson=>lesson.find('.lesson-action').text())).toEqual(['生成本节课件','继续上课','回放'])
    expect(lessons[2]!.get('.lesson-status--done').text()).toBe('✓')
    expect(teaching.generatePpt).not.toHaveBeenCalled()
    expect(teaching.start).not.toHaveBeenCalled()
  })
})
afterEach(() => { wrapper?.unmount(); wrapper = undefined; vi.unstubAllGlobals() })

describe('manual lesson preparation and explicit classroom actions', () => {
  it('sends the selected teaching rate without speeding up already synthesized audio', async () => {
    const audio={preload:'',src:'',volume:1,playbackRate:1,pause:vi.fn(),play:vi.fn().mockResolvedValue(undefined)}
    vi.stubGlobal('Audio',class {constructor(){return audio}})
    const send=vi.fn()
    vi.mocked(openClassroomTransport).mockReturnValue({send,close:vi.fn()})
    wrapper=mount(LiveClassroom,{props:{unit,session:{session_id:'rate-session',resumed:false,position:{slide:0,unit_index:0}}},global:{stubs:{SlideView:true}}})
    const handlers=vi.mocked(openClassroomTransport).mock.calls[0]![1]
    handlers.onStatus('open')
    await flushPromises()
    await wrapper.get('.live-controls select').setValue('1.2')
    expect(send).toHaveBeenLastCalledWith({t:'rate',value:1.2})
    expect(audio.playbackRate).toBe(1)
    handlers.onFrame({kind:'audio',seq:1,b64:'YXVkaW8=',mime:'audio/mpeg'})
    await flushPromises()
    expect(audio.playbackRate).toBe(1)
    expect(audio.play).toHaveBeenCalledOnce()
  })

  it('emits completion when the real runner sends a flat recap frame', async () => {
    vi.stubGlobal('Audio', class { preload=''; src=''; pause() {} play() { return Promise.resolve() } })
    const send=vi.fn()
    vi.mocked(openClassroomTransport).mockReturnValue({send,close:vi.fn()})
    wrapper=mount(LiveClassroom,{props:{unit,session:{session_id:'real-session',resumed:false,position:{slide:0,unit_index:0}}},global:{stubs:{SlideView:true}}})
    const handlers=vi.mocked(openClassroomTransport).mock.calls[0]![1]
    handlers.onFrame({kind:'segment_start',seq:1,text:'先观察水平方向'})
    handlers.onFrame({kind:'segment_end',seq:1,text:'先观察水平方向'})
    await flushPromises()
    expect(wrapper.get('.live-caption').text()).toBe('先观察水平方向')
    const flat=parseServerFrame({kind:'recap',completed:true,elapsed_sec:300,qa_count:2,topics:['平抛运动']})!
    handlers.onFrame(flat)
    await flushPromises()
    expect(wrapper.get('.live-caption').text()).not.toBe('先观察水平方向')
    expect(wrapper.emitted('done')?.[0]?.[0]).toMatchObject({completed:true,elapsed_sec:300,qa_count:2})
    expect(parseServerFrame({kind:'recap',recap:{completed:false,elapsed_sec:100,qa_count:0,topics:[]}})).toMatchObject({recap:{completed:false,elapsed_sec:100}})
  })

  it('does not prepare or start on entry; crossing prerequisites requires a second explicit click', async () => {
    await open(LessonLearningView)
    expect(teaching.generatePpt).not.toHaveBeenCalled()
    expect(teaching.start).not.toHaveBeenCalled()
    vi.mocked(teaching.generatePpt).mockRejectedValueOnce(new ApiError(409, 'out_of_order', '前置课程未完成'))
    await wrapper!.get('.teaching-button--primary').trigger('click')
    await flushPromises()
    expect(teaching.generatePpt).toHaveBeenCalledWith('unit-2', false)
    expect(wrapper!.get('[role="alertdialog"]').text()).toContain('仍要生成')
    expect(teaching.generatePpt).toHaveBeenCalledTimes(1)
    vi.mocked(teaching.generatePpt).mockResolvedValueOnce({ id: 'job-1', status: 'succeeded', stage: 'ready', percent: 100 })
    vi.mocked(teaching.unit).mockResolvedValueOnce({ ...unit, action: 'start', preparation: { ppt_status: 'ready', script_status: 'ready' } })
    await wrapper!.get('[role="alertdialog"] .teaching-button--primary').trigger('click')
    await flushPromises()
    expect(teaching.generatePpt).toHaveBeenLastCalledWith('unit-2', true)
    expect(teaching.start).not.toHaveBeenCalled()
    expect(wrapper!.text()).toContain('开始上课')
    expect(wrapper!.find('[data-live]').exists()).toBe(false)
  })

  it('resumes an unfinished session only after clicking continue', async () => {
    vi.mocked(teaching.unit).mockResolvedValue({ ...unit, action: 'continue', learning: { status: 'in_progress', session_id: 'saved-session' } })
    vi.mocked(teaching.start).mockResolvedValue({ session_id: 'saved-session', resumed: true, position: { slide: 2, unit_index: 4 } })
    await open(LessonLearningView)
    expect(teaching.start).not.toHaveBeenCalled()
    await wrapper!.get('.teaching-button--primary').trigger('click')
    await flushPromises()
    expect(teaching.start).toHaveBeenCalledWith('unit-2')
    expect(wrapper!.find('[data-live]').exists()).toBe(true)
  })

  it('completed lessons expose replay without opening a new classroom or regeneration', async () => {
    vi.mocked(teaching.unit).mockResolvedValue({ ...unit, action: 'replay', learning: { status: 'completed', session_id: 'finished-session' } })
    vi.mocked(teaching.report).mockResolvedValue({ completed: true, elapsed_sec: 300, qa_count: 2, topics: ['平抛运动'] })
    await open(LessonLearningView)
    await wrapper!.get('.teaching-button--primary').trigger('click')
    await flushPromises()
    expect(wrapper!.find('[data-replay]').exists()).toBe(true)
    expect(teaching.start).not.toHaveBeenCalled()
    expect(teaching.generatePpt).not.toHaveBeenCalled()
    expect(wrapper!.text()).toContain('本次课堂报告')
  })

  it('saving a confirmed outline does not trigger lesson PPT preparation', async () => {
    const builder = { id: 'builder-1', phase: 'editing_outline', revision: 3, messages: [], requirements: null, task: null,
      outline: { course_title: '高中物理必修二', chapters: [{ title: '曲线运动', units: [{ title: '平抛运动' }] }] } }
    vi.mocked(teaching.getBuilder).mockResolvedValue(builder)
    vi.mocked(teaching.confirmOutline).mockResolvedValue({ ...builder, phase: 'ready', revision: 4, course_id: 'course-1' })
    await open(GenerateView, '/generate?builder=builder-1')
    await wrapper!.get('.teaching-panel .teaching-button--primary').trigger('click')
    await flushPromises()
    expect(teaching.confirmOutline).toHaveBeenCalledWith(builder)
    expect(wrapper!.text()).toContain('课程已保存')
    expect(teaching.generatePpt).not.toHaveBeenCalled()
    expect(teaching.start).not.toHaveBeenCalled()
  })
})

const events: ReplayEvent[] = [
  { seq: 1, offset_ms: 0, kind: 'page', payload: { kind: 'page', slide_index: 0, slide_count: 2, media_base: '/api/v1/units/unit-2/media/', slide: { index: 0, elements: [], reveal: ['formula'] } } },
  { seq: 2, offset_ms: 100, kind: 'segment_start', payload: { kind: 'segment_start', seq: 1, text: '先观察水平方向', ops: [{ op: 'reveal', target: 'formula' }], marker: { element_id: 'formula' } } },
  { seq: 3, offset_ms: 250, kind: 'segment_end', payload: { kind: 'segment_end', seq: 1, text: '先观察水平方向' } },
  { seq: 4, offset_ms: 300, kind: 'transcript', payload: { kind: 'transcript', speaker: 'student', text: '为什么水平方向没有加速度？' } },
  { seq: 5, offset_ms: 500, kind: 'page', payload: { kind: 'page', slide_index: 1, slide_count: 2, slide: { index: 1, elements: [] } } },
]

describe('recorded classroom replay', () => {
  it('reconstructs the actual slide, reveal marker and historical questions at a selected time', () => {
    const middle = replayAt(events, 200)
    expect(middle.slideIndex).toBe(0)
    expect(middle.slide?.media_base).toBe('/api/v1/units/unit-2/media/')
    expect(middle.caption).toBe('先观察水平方向')
    expect(middle.hidden).toEqual(['formula'])
    expect(middle.revealed).toEqual(['formula'])
    expect(middle.anchor).toBe('formula')
    const later = replayAt(events, 400)
    expect(later.caption).toBe('先观察水平方向')
    expect(later.transcript).toEqual([{ who: '老师', text: '先观察水平方向' }, { who: '你', text: '为什么水平方向没有加速度？' }])
    expect(replayAt(events, 600).slideIndex).toBe(1)
    expect(replayAt(events, 600).caption).toBe('')
    expect(replayAt(events, 600).revealed).toEqual([])
    expect(replayAt(events, 50).transcript).toEqual([])
    expect(replayAt([...events,{seq:6,offset_ms:700,kind:'segment_start',payload:{kind:'segment_start',seq:2,text:'再观察竖直方向'}},{seq:7,offset_ms:800,kind:'recap',payload:{kind:'recap',completed:true,elapsed_sec:1,qa_count:1,topics:[]}}],900).caption).toBe('')
  })

  it('loads every archive page and never opens a WebSocket or question composer', async () => {
    const socket = vi.fn()
    vi.stubGlobal('WebSocket', socket)
    vi.stubGlobal('Audio', class { preload = ''; src = ''; pause() {} play() { return Promise.resolve() } })
    vi.mocked(teaching.replay)
      .mockResolvedValueOnce({ session_id: 's-1', duration_sec: 1, events: events.slice(0, 2), next_cursor: 2 })
      .mockResolvedValueOnce({ session_id: 's-1', duration_sec: 1, events: events.slice(2), next_cursor: null })
    wrapper = mount(ReplayClassroom, { props: { sessionId: 's-1' }, global: { stubs: { SlideView: true } } })
    await flushPromises()
    expect(teaching.replay).toHaveBeenNthCalledWith(1, 's-1', 0)
    expect(teaching.replay).toHaveBeenNthCalledWith(2, 's-1', 2)
    expect(wrapper.text()).toContain('播放回放')
    await wrapper.get('input[type="range"]').setValue(400)
    expect(wrapper.text()).toContain('为什么水平方向没有加速度？')
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(socket).not.toHaveBeenCalled()
  })
})

describe('owned learning archive', () => {
  it('fetches actual reports and aggregate statistics when opening the records tab', async () => {
    vi.mocked(fetchProfile).mockResolvedValue(emptyProfile())
    vi.mocked(teaching.learningRecords).mockResolvedValue({items:[{
      id:'record-1',session_id:'finished-session',unit_id:'unit-2',course_id:'course-1',title:'平抛运动',subject:'物理',
      created_at:'2026-11-22T12:00:00Z',summary:'本次课堂讨论了水平与竖直方向的运动。',
      details:{elapsed_sec:300,qa_count:2,reexplain_count:1,questions:['水平方向有加速度吗？']},
    }]})
    vi.mocked(teaching.learningStats).mockResolvedValue({completed_units:1,elapsed_sec:300,qa_count:2,reexplain_count:1})
    const router=createRouter({history:createMemoryHistory(),routes:[
      {path:'/',component:MyProfileView},{path:'/onboarding',name:'onboarding',component:{template:'<p>edit</p>'}},
      {path:'/units/:unitId',name:'app-unit',component:{template:'<p>unit</p>'}},
      {path:'/courses',name:'app-courses',component:{template:'<p>courses</p>'}},
    ]})
    await router.push('/')
    wrapper=mount(MyProfileView,{global:{plugins:[router]}})
    await flushPromises()
    expect(teaching.learningRecords).not.toHaveBeenCalled()
    await wrapper.findAll('.profile-tabs button')[1]!.trigger('click')
    await flushPromises()
    expect(teaching.learningRecords).toHaveBeenCalledOnce()
    expect(teaching.learningStats).toHaveBeenCalledOnce()
    expect(wrapper.get('.profile-stats').text()).toContain('5:00')
    expect(wrapper.get('.profile-learning-record').text()).toContain('水平方向有加速度吗？')
    expect(wrapper.get('.profile-learning-record a').attributes('href')).toBe('/units/unit-2')
    expect(wrapper.text()).not.toContain('暂无学习记录')
  })
})
