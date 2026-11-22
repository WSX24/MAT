/* Executes the real frontend API modules against a disposable HTTP backend.
 * This is an API integration test, not a substitute for browser interaction QA.
 */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

const root = path.resolve(__dirname, '..')
const base = process.env.MAT_TEST_BASE_URL
if (!base) throw new Error('Set MAT_TEST_BASE_URL to a disposable backend, e.g. http://127.0.0.1:18001')
const origin = new URL(base).origin
const cookies = new Map()
const cache = new Map()
const window = new EventTarget()
let offline = false
async function browserFetch(url, options = {}) {
  if (offline) throw new TypeError('test network failure')
  const headers = new Headers(options.headers)
  headers.set('Origin', origin)
  headers.set('Cookie', [...cookies].map(([key, value]) => `${key}=${value}`).join('; '))
  const response = await fetch(new URL(url, origin), { ...options, headers })
  for (const header of response.headers.getSetCookie()) {
    const [pair] = header.split(';')
    const [key, ...rest] = pair.split('=')
    if (/max-age=0/i.test(header)) cookies.delete(key)
    else cookies.set(key, rest.join('='))
  }
  return response
}
function load(filename) {
  if (!path.extname(filename)) filename += '.ts'
  if (cache.has(filename)) return cache.get(filename)
  const module = { exports: {} }
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText, {
    module, exports: module.exports, fetch: browserFetch, window, Event,
    require: name => name.startsWith('.') ? load(path.resolve(path.dirname(filename), name)) : require(name),
  }, { filename })
  cache.set(filename, module.exports)
  return module.exports
}

async function main() {
  const accounts = load(path.join(root, 'src/api/accounts.ts'))
  const profiles = load(path.join(root, 'src/api/profiles.ts'))
  const client = load(path.join(root, 'src/api/client.ts'))
  const q = load(path.join(root, 'src/data/profileQuestionnaire.ts'))
  let count = 0
  const check = (name, run) => { run(); count++; console.log('PASS ' + name) }
  const catalog = JSON.parse(fs.readFileSync(path.join(root, '../backend/app/profile_catalog.json'), 'utf8'))
  check('frontend/backend questionnaire catalog parity', () => {
    const toJson = value => JSON.stringify(value)
    assert.equal(toJson(catalog.abilities), toJson(Object.fromEntries(q.defaultSubjects.map(s => [s, q.getSubjectAbilities(s).map(d => d.code)]))))
    for (const [key, values] of Object.entries({teaching_preferences:q.teachingOptions.map(v=>v.title),presentation_preferences:q.presentationOptions,reinforcement_preferences:q.reinforcementOptions})) assert.equal(toJson(catalog[key]), toJson(values))
    assert.equal(toJson(catalog.grades), toJson(q.gradesByStage))
  })
  assert.equal(await accounts.loadCurrentUser(), null)
  check('unauthenticated session is rejected', () => assert.equal(accounts.currentUser.value, null))
  const email = `smoke-${Date.now()}@example.com`
  const password = 'smoke-test-password'
  await accounts.registerAccount({email,password,password_confirm:password})
  check('registration establishes actual server session', () => { assert.equal(accounts.currentUser.value.email,email); assert.ok(cookies.has('mat_session')) })
  let profile = await profiles.fetchProfile()
  check('empty questionnaire is mapped without default preferences', () => { assert.equal(profile.stage,''); assert.equal(profile.teaching_pace,''); assert.equal(profile.subject_profiles.length,0) })
  Object.assign(profile, {stage:'高中',grade:'高一',teaching_preferences:['多用生活中的类比'],presentation_preferences:['相近概念放在一起对比'],teaching_pace:'slow',interaction_frequency:'key_points',reinforcement_preferences:['对比常见错误与正确做法'],preference_notes:'出现新术语时解释含义'})
  profile.subject_profiles = q.defaultSubjects.map(subject => ({subject,level:'学过一些，但还不熟悉',description:'',ability_ratings:Object.fromEntries(q.getSubjectAbilities(subject).map((d,i)=>[d.code,i%5+1]))}))
  profile = await profiles.saveProfile(profile, [])
  check('real questionnaire save returns revision and all nine subjects', () => { assert.equal(profile.profile_revision,2);assert.equal(profile.subject_profiles.length,9);assert.equal(profile.teaching_pace,'slow') })
  const old = JSON.parse(JSON.stringify(profile))
  profile.preference_notes='编辑后的说明'
  const names = profile.subject_profiles.map(v=>v.subject)
  profile.subject_profiles=profile.subject_profiles.filter(v=>v.subject!=='地理')
  profile.teaching_pace=''
  profile.subject_profiles.find(v=>v.subject==='数学').ability_ratings.calculation=null
  profile = await profiles.saveProfile(profile,names)
  check('editing clears scalar/ability and removes deselected subject', () => { assert.equal(profile.teaching_pace,'');assert.equal(profile.subject_profiles.length,8);assert.equal(profile.subject_profiles.find(v=>v.subject==='数学').ability_ratings.calculation,null) })
  await assert.rejects(profiles.saveProfile(old,names), error=>error instanceof client.ApiError&&error.code==='stale_revision')
  check('stale form is not silently overwritten',()=>assert.equal(profile.profile_revision,3))
  // Another browser tab rotates the CSRF cookie; real client must recover once.
  await browserFetch('/api/v1/auth/csrf')
  profile = await profiles.saveProfile(profile, profile.subject_profiles.map(v=>v.subject))
  check('CSRF rotation in another tab is handled',()=>assert.equal(profile.profile_revision,4))
  offline=true
  await assert.rejects(profiles.fetchProfile(),error=>error instanceof client.ApiError&&error.code==='network_error')
  offline=false
  check('network error is surfaced rather than reported as success',()=>assert.equal(accounts.currentUser.value.email,email))
  await accounts.logoutAccount()
  assert.equal(await accounts.loadCurrentUser(),null)
  check('logout revokes session and clears client identity',()=>assert.equal(accounts.currentUser.value,null))
  await assert.rejects(accounts.loginAccount(email,'incorrect-password'),error=>error.status===401)
  await accounts.loginAccount(email,password)
  profile=await profiles.fetchProfile()
  check('login restores saved questionnaire',()=>{assert.equal(profile.preference_notes,'编辑后的说明');assert.equal(profile.subject_profiles.length,8)})
  // Switching account must not allow an old page to overwrite the new profile.
  await accounts.registerAccount({email:`other-${Date.now()}@example.com`,password,password_confirm:password})
  await assert.rejects(profiles.saveProfile(profile,[]),error=>error.code==='account_changed')
  const other=await profiles.fetchProfile()
  check('different accounts retain independent profiles',()=>{assert.equal(other.subject_profiles.length,0);assert.equal(other.preference_notes,'')})
  await accounts.logoutAccount()
  console.log(`Total passed: ${count}`)
}
main().catch(error=>{ console.error(error.message); process.exitCode=1 })
