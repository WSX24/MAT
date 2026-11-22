import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import App from '../src/App.vue'
import router from '../src/router'
import { currentUser } from '../src/api/accounts'
import { clearCsrf } from '../src/api/client'
import { fetchProfile } from '../src/api/profiles'

vi.mock('../src/views/GenerateView.vue', () => ({ default: { template: '<p>课程原型占位</p>' } }))

const base = process.env.MAT_TEST_BASE_URL
if (!base) throw new Error('MAT_TEST_BASE_URL must point to a disposable test backend')
const nativeFetch = globalThis.fetch
const cookies = new Map<string, string>()
let wrapper: VueWrapper | undefined
let serial = 0
const password = 'component-test-password'

beforeEach(() => {
  cookies.clear()
  currentUser.value = null
  clearCsrf()
  window.scrollTo = vi.fn()
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const headers = new Headers(init.headers)
    headers.set('Origin', new URL(base!).origin)
    headers.set('Cookie', [...cookies].map(([key, value]) => `${key}=${value}`).join('; '))
    const response = await nativeFetch(new URL(input, base), { ...init, headers })
    for (const cookie of response.headers.getSetCookie()) {
      const [pair] = cookie.split(';')
      const [key, ...value] = pair!.split('=')
      if (/max-age=0/i.test(cookie)) cookies.delete(key!)
      else cookies.set(key!, value.join('='))
    }
    return response
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.unstubAllGlobals()
})

async function until(predicate: () => boolean) {
  const deadline = Date.now() + 6000
  while (!predicate() && Date.now() < deadline) {
    await flushPromises()
    await new Promise(resolve => setTimeout(resolve, 15))
  }
  expect(predicate()).toBe(true)
}

async function open(path: string) {
  await router.replace(path)
  wrapper = mount(App, { attachTo: document.body, global: { plugins: [router] } })
  await router.isReady()
  await flushPromises()
}

async function register() {
  const email = `component-${Date.now()}-${serial++}@example.com`
  await open('/auth?mode=register')
  await wrapper!.get('#regEmail').setValue(email)
  await wrapper!.get('#regPassword').setValue(password)
  await wrapper!.get('#regPasswordConfirm').setValue(password)
  await wrapper!.get('form.auth-form').trigger('submit')
  await until(() => router.currentRoute.value.name === 'onboarding' && wrapper!.find('#student-stage').exists())
  return email
}

async function step(number: number) {
  await wrapper!.findAll('.questionnaire-steps button')[number - 1]!.trigger('click')
  await until(() => wrapper!.find('.questionnaire-fields').exists() && Number(router.currentRoute.value.query.step) === number)
}

describe('real account and questionnaire page flow against HTTP backend', () => {
  it('redirects unauthenticated deep links and validates confirmation without registering', async () => {
    await open('/app/profile')
    expect(router.currentRoute.value.name).toBe('auth')
    expect(router.currentRoute.value.query.redirect).toBe('/app/profile')
    await wrapper!.findAll('.tabs button')[1]!.trigger('click')
    await wrapper!.get('#regEmail').setValue('confirmation@example.com')
    await wrapper!.get('#regPassword').setValue(password)
    await wrapper!.get('#regPasswordConfirm').setValue('different-password')
    await wrapper!.get('form.auth-form').trigger('submit')
    expect(wrapper!.get('.auth-form-error').text()).toContain('两次密码不一致')
    expect(currentUser.value).toBeNull()
  })

  it('registers, saves questionnaire, cancels/commits edits, logs out and restores on login', async () => {
    const email = await register()
    await wrapper!.get('#student-stage').setValue('高中')
    await wrapper!.get('#student-grade').setValue('高一')
    await step(2)
    const math = wrapper!.findAll('.subject-choices label').find(label => label.text() === '数学')!
    await math.get('input').setValue(true)
    await wrapper!.get('input[name="数学-ability-calculation"][value="3"]').setValue(true)
    await step(3)
    expect(wrapper!.get('.preference-fieldset legend').text()).toMatch(/^3\./)
    await wrapper!.get('input[value="多用生活中的类比"]').setValue(true)
    await wrapper!.get('input[name="teaching-pace"][value="slow"]').setValue(true)
    await wrapper!.get('input[name="interaction-frequency"][value="key_points"]').setValue(true)
    await wrapper!.get('#preference-notes').setValue('先说明公式中的字母')
    await wrapper!.get('.questionnaire-footer .primary-button').trigger('click')
    await until(() => router.currentRoute.value.name === 'app-generate')
    expect((await fetchProfile()).subject_profiles[0]!.ability_ratings.calculation).toBe(3)
    await router.push('/app/profile')
    await until(() => wrapper!.text().includes('先说明公式中的字母'))
    await wrapper!.get('.edit-profile-link').trigger('click')
    await until(() => wrapper!.find('#student-stage').exists())
    expect((wrapper!.get('#student-grade').element as HTMLSelectElement).value).toBe('高一')
    await step(3)
    await wrapper!.get('#preference-notes').setValue('取消的内容')
    await wrapper!.get('.quiet-button').trigger('click')
    await until(() => router.currentRoute.value.name === 'app-profile' && wrapper!.text().includes('先说明公式中的字母'))
    expect((await fetchProfile()).preference_notes).toBe('先说明公式中的字母')
    await wrapper!.get('.edit-profile-link').trigger('click')
    await until(() => wrapper!.find('#student-stage').exists())
    await step(3)
    await wrapper!.get('#preference-notes').setValue('保存后的内容')
    await wrapper!.get('.questionnaire-footer .primary-button').trigger('click')
    await until(() => router.currentRoute.value.name === 'app-profile' && wrapper!.text().includes('保存后的内容'))
    await wrapper!.get('.app-logout').trigger('click')
    await until(() => router.currentRoute.value.name === 'auth')
    await wrapper!.get('#loginEmail').setValue(email)
    await wrapper!.get('#loginPassword').setValue('wrong-password')
    await wrapper!.get('form.auth-form').trigger('submit')
    await until(() => wrapper!.find('.auth-form-error').exists())
    expect(wrapper!.get('.auth-form-error').text()).toContain('邮箱或密码不正确')
    await wrapper!.get('#loginPassword').setValue(password)
    await wrapper!.get('form.auth-form').trigger('submit')
    await until(() => router.currentRoute.value.name === 'app-generate')
    await router.push('/app/profile')
    await until(() => wrapper!.text().includes('保存后的内容'))
    expect(currentUser.value?.email).toBe(email)
    // Simulate loss of in-memory state while keeping the server cookie.
    wrapper!.unmount()
    wrapper = undefined
    currentUser.value = null
    await router.replace('/auth')
    await open('/app/profile')
    await until(() => wrapper!.text().includes('保存后的内容'))
    expect(currentUser.value?.email).toBe(email)
  })

  it('allows skipping onboarding and ignores old browser preview profiles', async () => {
    localStorage.setItem('zhishu-preview-profile:guest', JSON.stringify({stage:'高中',preference_notes:'旧预览资料'}))
    await register()
    await wrapper!.get('#student-stage').setValue('大学')
    await wrapper!.get('.quiet-button').trigger('click')
    await until(() => router.currentRoute.value.name === 'app-generate')
    const saved = await fetchProfile()
    expect(saved.stage).toBe('')
    expect(saved.preference_notes).toBe('')
    expect(saved.subject_profiles).toEqual([])
    localStorage.clear()
  })
})
