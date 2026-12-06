import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import PreparationProgress from '../src/features/preparation/PreparationProgress.vue'
import LessonLearningView from '../src/views/LessonLearningView.vue'
import { teaching } from '../src/api/teaching'
import { ApiError } from '../src/api/client'
import type { Job, UnitView } from '../src/api/teachingTypes'

vi.mock('../src/api/teaching', async importOriginal => {
  const original = await importOriginal<typeof import('../src/api/teaching')>()
  return { ...original, teaching: Object.fromEntries(Object.keys(original.teaching).map(key => [key, vi.fn()])) }
})
let wrapper: VueWrapper | undefined
const visibility = Object.getOwnPropertyDescriptor(document, 'visibilityState')
const job: Job = { id:'job',status:'running',stage:'组织逐页内容',percent:13,ppt_status:'running',script_status:'not_started',updates:[{seq:1,at:'2026-11-25T12:00:00Z',stage:'组织逐页内容',percent:13,message:'正在组织逐页讲解安排。'}] }
const unit: UnitView = { id:'unit',course_id:'course',title:'氯气与水的反应',chapter:'氯气',order_index:1,action:'view_preparation',preparation:{ppt_status:'running',script_status:'not_started'},learning:{status:'not_started'},job }
const advanced: Job = {...job,stage:'制作课件页面',percent:42,updates:[...job.updates!,{seq:2,at:'2026-11-25T12:00:02Z',stage:'制作课件页面',percent:42,message:'正在制作第 4/13 页的文字与图示。'}]}
function visible(value: string) { Object.defineProperty(document,'visibilityState',{configurable:true,value});document.dispatchEvent(new Event('visibilitychange')) }

beforeEach(() => {
  vi.resetAllMocks();vi.useFakeTimers();visible('visible')
  vi.mocked(teaching.unit).mockResolvedValue(structuredClone(unit))
  vi.mocked(teaching.unitPpt).mockResolvedValue({unit_id:'unit',has_ppt:false,job:advanced,preparation:unit.preparation})
})
afterEach(() => {
  wrapper?.unmount();wrapper=undefined;vi.useRealTimers()
  if(visibility)Object.defineProperty(document,'visibilityState',visibility)
  else delete (document as unknown as Record<string,unknown>).visibilityState
})
async function open() {
  const router=createRouter({history:createMemoryHistory(),routes:[
    {path:'/units/:unitId',component:LessonLearningView},
    {path:'/courses/:id',name:'app-course-detail',component:{template:'<p>course</p>'}},
    {path:'/courses',name:'app-courses',component:{template:'<p>courses</p>'}},
  ]})
  await router.push('/units/unit');await router.isReady()
  wrapper=mount(LessonLearningView,{global:{plugins:[router]}})
  await flushPromises()
}

describe('preparation loading experience',()=>{
  it('uses only received progress, deduplicates work updates and has an indeterminate submission state',async()=>{
    wrapper=mount(PreparationProgress,{props:{job:{...advanced,updates:[...advanced.updates!,advanced.updates![1]!]}}})
    expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('42')
    expect(wrapper.findAll('.preparation-update-list li')).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(8000)
    expect(wrapper.get('.preparation-percent').text()).toBe('42%')
    await wrapper.setProps({submitting:true,job:null})
    expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBeUndefined()
    expect(wrapper.text()).toContain('正在读取教学设计')
  })

  it('polls the preparation endpoint and updates actual progress without repeating generation',async()=>{
    await open()
    expect(wrapper!.get('.preparation-percent').text()).toBe('13%')
    await vi.advanceTimersByTimeAsync(1500);await flushPromises()
    expect(teaching.unitPpt).toHaveBeenCalledTimes(1)
    expect(wrapper!.get('.preparation-percent').text()).toBe('42%')
    expect(wrapper!.text()).toContain('正在制作第 4/13 页')
    await vi.advanceTimersByTimeAsync(1500);await flushPromises()
    expect(wrapper!.findAll('.preparation-update-list li')).toHaveLength(2)
    expect(teaching.unit).toHaveBeenCalledTimes(1)
    expect(teaching.generatePpt).not.toHaveBeenCalled()
  })

  it('retains progress through a query failure and automatically recovers',async()=>{
    vi.mocked(teaching.unitPpt).mockRejectedValueOnce(new ApiError(0,'network_error','offline'))
    await open();await vi.advanceTimersByTimeAsync(1500);await flushPromises()
    expect(wrapper!.get('.preparation-percent').text()).toBe('13%')
    expect(wrapper!.text()).toContain('正在自动重试')
    await vi.advanceTimersByTimeAsync(1500);await flushPromises()
    expect(wrapper!.get('.preparation-percent').text()).toBe('42%')
    expect(wrapper!.text()).not.toContain('正在自动重试')
    expect(teaching.generatePpt).not.toHaveBeenCalled()
  })

  it('stops polling at completion and reads the final lesson action',async()=>{
    vi.mocked(teaching.unit).mockResolvedValueOnce(unit).mockResolvedValueOnce({...unit,action:'start',job:{...advanced,status:'succeeded',percent:100},preparation:{ppt_status:'ready',script_status:'ready'}})
    vi.mocked(teaching.unitPpt).mockResolvedValueOnce({unit_id:'unit',has_ppt:true,job:{...advanced,status:'succeeded',percent:100},preparation:{ppt_status:'ready',script_status:'ready'}})
    await open();await vi.advanceTimersByTimeAsync(1500);await flushPromises()
    expect(wrapper!.text()).toContain('开始上课')
    expect(wrapper!.find('[role="progressbar"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(12000)
    expect(teaching.unitPpt).toHaveBeenCalledTimes(1)
    expect(teaching.start).not.toHaveBeenCalled()
  })

  it('does not overlap requests, and aborts an in-flight poll on unmount',async()=>{
    let resolve!: (value: Awaited<ReturnType<typeof teaching.unitPpt>>) => void
    vi.mocked(teaching.unitPpt).mockImplementationOnce(()=>new Promise(done=>{resolve=done}))
    await open();await vi.advanceTimersByTimeAsync(1500)
    const signal=vi.mocked(teaching.unitPpt).mock.calls[0]![1]!
    await vi.advanceTimersByTimeAsync(9000)
    expect(teaching.unitPpt).toHaveBeenCalledTimes(1)
    wrapper!.unmount();wrapper=undefined
    expect(signal.aborted).toBe(true)
    resolve({unit_id:'unit',has_ppt:false,job:advanced,preparation:unit.preparation})
    await flushPromises();await vi.advanceTimersByTimeAsync(10000)
    expect(teaching.unitPpt).toHaveBeenCalledTimes(1)
  })

  it('pauses polling while hidden and refreshes immediately when visible',async()=>{
    await open();visible('hidden')
    await vi.advanceTimersByTimeAsync(10000)
    expect(teaching.unitPpt).not.toHaveBeenCalled()
    visible('visible');await flushPromises()
    expect(teaching.unitPpt).toHaveBeenCalledTimes(1)
    expect(wrapper!.get('.preparation-percent').text()).toBe('42%')
  })

  it('stops on authorization or ownership errors instead of retrying indefinitely',async()=>{
    vi.mocked(teaching.unitPpt).mockRejectedValue(new ApiError(404,'not_found','找不到这个知识小节'))
    await open();await vi.advanceTimersByTimeAsync(1500);await flushPromises()
    await vi.advanceTimersByTimeAsync(12000)
    expect(teaching.unitPpt).toHaveBeenCalledTimes(1)
    expect(wrapper!.text()).toContain('找不到这个知识小节')
  })
})
