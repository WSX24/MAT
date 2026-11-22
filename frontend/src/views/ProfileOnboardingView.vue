<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import SubjectAbilityTable from '../components/SubjectAbilityTable.vue'
import { emptyProfile } from '../data/studentProfile'
import { fetchProfile, saveProfile } from '../api/profiles'
import { ApiError } from '../api/client'
import { defaultSubjects, gradesByStage, interactionOptions, learningStages, paceOptions, presentationOptions, reinforcementOptions, subjectLevels, teachingOptions } from '../data/profileQuestionnaire'

const route = useRoute()
const router = useRouter()
const profile = reactive(emptyProfile())
const titleElement = ref<HTMLElement | null>(null)
const customSubject = ref('')
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const formError = ref('')
const conflicted = ref(false)
const originalSubjects = ref<string[]>([])
const isEditing = computed(() => route.query.mode === 'edit')
const step = computed(() => {
  const value = Number(route.query.step)
  return Number.isInteger(value) && value >= 1 && value <= 3 ? value : 1
})
const steps = [
  { title: '学习阶段', heading: '1. 你目前处于哪个学习阶段？', description: '选择学段与年级，也可以暂时留空。' },
  { title: '学习基础', heading: '2. 关于学习基础，你想补充些什么？', description: '选择想补充基础的科目，不必一次填写所有科目。' },
  { title: '学习偏好', heading: '你希望怎样学习？', description: '五组偏好分别填写，没有特别偏好可以直接留空。' },
]
const currentStep = computed(() => steps[step.value - 1]!)
const gradeOptions = computed(() => gradesByStage[profile.stage] ?? [])
const subjects = computed(() => [...new Set([...defaultSubjects, ...profile.subject_profiles.map((item) => item.subject)])])

async function loadStudentProfile() {
  loading.value = true
  loadError.value = ''
  formError.value = ''
  conflicted.value = false
  try {
    const saved = await fetchProfile()
    Object.assign(profile, saved)
    originalSubjects.value = saved.subject_profiles.map((item) => item.subject)
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '资料读取失败，请重试。'
  } finally { loading.value = false }
}
onMounted(loadStudentProfile)

watch(step, async () => {
  await nextTick()
  titleElement.value?.focus({ preventScroll: true })
})

function goToStep(value: number) {
  void router.replace({ name: 'onboarding', query: { ...route.query, step: String(value) } })
}

function toggleSubject(subject: string) {
  const index = profile.subject_profiles.findIndex((item) => item.subject === subject)
  if (index >= 0) profile.subject_profiles.splice(index, 1)
  else profile.subject_profiles.push({ subject, level: '', description: '', ability_ratings: {} })
}

function changeStage() {
  profile.grade = ''
  profile.stage_description = ''
}

function addSubject() {
  const value = customSubject.value.trim()
  if (!value) return
  if (!profile.subject_profiles.some((item) => item.subject === value)) {
    profile.subject_profiles.push({ subject: value, level: '', description: '', ability_ratings: {} })
  }
  customSubject.value = ''
}

async function finish() {
  if (loading.value || saving.value || loadError.value) return
  saving.value = true
  formError.value = ''
  conflicted.value = false
  try {
    Object.assign(profile, await saveProfile(profile, originalSubjects.value))
    await router.push({ name: isEditing.value ? 'app-profile' : 'app-generate' })
  } catch (error) {
    formError.value = error instanceof Error ? error.message : '保存失败，请重试。'
    conflicted.value = error instanceof ApiError && error.status === 409
  } finally { saving.value = false }
}

function leave() {
  if (saving.value) return
  void router.push({ name: isEditing.value ? 'app-profile' : 'app-generate' })
}
</script>

<template>
  <div class="profile-onboarding">
    <header class="questionnaire-header">
      <RouterLink class="questionnaire-brand" to="/">智塾</RouterLink>
      <button class="quiet-button" type="button" :disabled="saving" @click="leave">{{ isEditing ? '取消编辑' : '暂时跳过' }}</button>
    </header>

    <main class="questionnaire-main">
      <h1>{{ isEditing ? '编辑基本资料' : '完善基本资料' }}</h1>
      <p class="questionnaire-description">这些信息将用于调整课件和讲解方式。所有内容均为选填。</p>

      <nav class="questionnaire-steps" aria-label="填写步骤">
        <button v-for="(item, index) in steps" :key="item.title" type="button"
          :class="{ active: step === index + 1 }"
          :disabled="saving"
          :aria-current="step === index + 1 ? 'step' : undefined" @click="goToStep(index + 1)">
          <span>{{ index + 1 }}.</span> {{ item.title }}
        </button>
      </nav>

      <p v-if="loading" class="field-description" role="status">正在读取你的基本资料…</p>
      <div v-else-if="loadError" class="storage-error" role="alert">{{ loadError }} <button type="button" class="secondary-button" @click="loadStudentProfile">重新读取</button></div>
      <fieldset v-else class="questionnaire-fields" :aria-label="currentStep.title" :disabled="saving">
        <h2 ref="titleElement" tabindex="-1">{{ currentStep.heading }}</h2>
        <p class="field-description">{{ currentStep.description }}</p>

        <template v-if="step === 1">
          <div class="two-fields">
            <div class="form-field">
              <label for="student-stage">学段</label>
              <select id="student-stage" v-model="profile.stage" @change="changeStage">
                <option value="">暂不填写</option>
                <option v-for="stage in learningStages" :key="stage" :value="stage">{{ stage }}</option>
              </select>
            </div>
            <div v-if="gradeOptions.length" class="form-field">
              <label for="student-grade">年级</label>
              <select id="student-grade" v-model="profile.grade">
                <option value="">暂不填写</option>
                <option v-for="grade in gradeOptions" :key="grade" :value="grade">{{ grade }}</option>
              </select>
            </div>
          </div>
          <div v-if="profile.stage === '其他'" class="form-field stage-description">
            <label for="stage-description">补充说明 <span>选填</span></label>
            <input id="stage-description" v-model="profile.stage_description" type="text" maxlength="100" placeholder="例如：毕业后自学">
          </div>
        </template>

        <template v-else-if="step === 2">
          <fieldset class="plain-fieldset">
            <legend class="sr-only">选择科目</legend>
            <div class="subject-choices">
              <label v-for="subject in subjects" :key="subject">
                <input type="checkbox" :checked="profile.subject_profiles.some((item) => item.subject === subject)" @change="toggleSubject(subject)">
                {{ subject }}
              </label>
            </div>
          </fieldset>
          <form class="custom-subject" @submit.prevent="addSubject">
            <label class="sr-only" for="custom-subject">其他科目</label>
            <input id="custom-subject" v-model="customSubject" maxlength="24" placeholder="其他科目">
            <button type="submit" :disabled="!customSubject.trim()">添加</button>
          </form>
          <fieldset v-for="(subject, index) in profile.subject_profiles" :key="subject.subject" class="subject-fields">
            <legend>2.{{ index + 1 }} {{ subject.subject }}：你觉得自己的基础怎么样？</legend>
            <div class="level-choices">
              <label><input v-model="subject.level" type="radio" :name="'subject-level-' + index" value="">暂不填写</label>
              <label v-for="level in subjectLevels" :key="level"><input v-model="subject.level" type="radio" :name="'subject-level-' + index" :value="level">{{ level }}</label>
            </div>
            <SubjectAbilityTable :subject="subject.subject" v-model:ratings="subject.ability_ratings" />
            <label class="subject-note-label" :for="'subject-note-' + index">补充说明 <span>选填</span></label>
            <textarea :id="'subject-note-' + index" v-model="subject.description" rows="2" maxlength="300" :placeholder="subject.subject === '物理' ? '例如：公式记得，但受力分析和综合题不太会' : '可以说说哪些内容熟悉、哪些还想加强'"></textarea>
          </fieldset>
          <p class="self-report-note">这里记录的是你的自我描述，不是测评结果。</p>
        </template>

        <template v-else>
          <fieldset class="plain-fieldset preference-fieldset">
            <legend>3. 遇到新知识时，你更喜欢老师怎么讲？</legend>
            <p class="choice-hint">可多选，选项可以同时成立；没有特别偏好可以不选。</p>
            <div class="checkbox-list">
              <label v-for="option in teachingOptions" :key="option.title"><input v-model="profile.teaching_preferences" type="checkbox" :value="option.title"><span>{{ option.title }}<small>{{ option.description }}</small></span></label>
            </div>
          </fieldset>
          <fieldset class="plain-fieldset preference-fieldset">
            <legend>4. 看课件时，哪些呈现方式对你更有帮助？</legend>
            <p class="choice-hint">可多选，也可以暂时留空。</p>
            <div class="checkbox-list">
              <label v-for="option in presentationOptions" :key="option"><input v-model="profile.presentation_preferences" type="checkbox" :value="option">{{ option }}</label>
            </div>
          </fieldset>
          <fieldset class="plain-fieldset preference-fieldset">
            <legend>5. 学习新内容时，你更希望怎样推进？</legend>
            <p class="choice-hint">单选，指内容推进节奏；播放语速可以在播放器中单独调整。</p>
            <div class="checkbox-list">
              <label><input v-model="profile.teaching_pace" type="radio" name="teaching-pace" value=""><span>暂不填写</span></label>
              <label v-for="option in paceOptions" :key="option.value"><input v-model="profile.teaching_pace" type="radio" name="teaching-pace" :value="option.value"><span>{{ option.label }}<small>{{ option.description }}</small></span></label>
            </div>
          </fieldset>
          <fieldset class="plain-fieldset preference-fieldset">
            <legend>6. 你希望老师多久主动提问一次？</legend>
            <p class="choice-hint">单选，只影响老师主动提问的频率。你仍可以随时主动提问。</p>
            <div class="checkbox-list">
              <label><input v-model="profile.interaction_frequency" type="radio" name="interaction-frequency" value=""><span>暂不填写</span></label>
              <label v-for="option in interactionOptions" :key="option.value"><input v-model="profile.interaction_frequency" type="radio" name="interaction-frequency" :value="option.value"><span>{{ option.label }}<small>{{ option.description }}</small></span></label>
            </div>
          </fieldset>
          <fieldset class="plain-fieldset preference-fieldset">
            <legend>7. 学完一个知识点后，哪种方式对你更有帮助？</legend>
            <p class="choice-hint">可多选，也可以暂时留空。</p>
            <div class="checkbox-list">
              <label v-for="option in reinforcementOptions" :key="option"><input v-model="profile.reinforcement_preferences" type="checkbox" :value="option">{{ option }}</label>
            </div>
          </fieldset>
          <div class="preference-notes">
            <label for="preference-notes">8. 还有什么讲课习惯，希望老师注意？ <span>选填</span></label>
            <textarea id="preference-notes" v-model="profile.preference_notes" rows="3" maxlength="300" placeholder="例如：出现新术语时先解释含义；公式里的字母第一次出现时说明意思。"></textarea>
            <p>最多 300 个字符。</p>
          </div>
        </template>
      </fieldset>

      <p v-if="formError" class="storage-error" role="alert">{{ formError }}</p>
      <button v-if="conflicted" class="secondary-button" type="button" @click="loadStudentProfile">放弃本次修改，重新载入已保存资料</button>
      <footer class="questionnaire-footer">
        <p>之后可在“我的档案”中修改。</p>
        <div>
          <button v-if="step > 1" class="secondary-button" type="button" :disabled="loading || !!loadError || saving" @click="goToStep(step - 1)">上一步</button>
          <button v-if="step < 3" class="primary-button" type="button" :disabled="loading || !!loadError || saving" @click="goToStep(step + 1)">下一步</button>
          <button v-else class="primary-button" type="button" :disabled="loading || !!loadError || saving" @click="finish">{{ saving ? '保存中…' : (isEditing ? '保存修改' : '保存并开始学习') }}</button>
        </div>
      </footer>
      <p class="local-note">资料保存在你的账号中。暂时跳过或取消编辑不会保存本次修改。</p>
    </main>
  </div>
</template>

<style scoped>
.profile-onboarding { min-height: 100svh; background: #fff; color: #222; font-family: "PingFang SC", "Microsoft YaHei", sans-serif; }
.questionnaire-header { max-width: 1120px; height: 84px; margin: auto; padding: 0 40px; display: flex; align-items: center; justify-content: space-between; }
.questionnaire-brand { font-size: 22px; font-weight: 650; letter-spacing: .04em; }
.quiet-button { padding: 8px 0; border: 0; background: none; color: #666; font-size: 13px; cursor: pointer; }
.quiet-button:hover { color: #222; text-decoration: underline; }
.questionnaire-main { max-width: 640px; padding: 0 24px 60px; margin: 48px auto 0; }
.questionnaire-main h1 { font-family: inherit; font-size: 25px; font-weight: 600; letter-spacing: 0; }
.questionnaire-description { margin-top: 12px; font-size: 13px; color: #777; line-height: 1.8; }
.questionnaire-steps { display: flex; gap: 32px; margin: 34px 0 35px; border-bottom: 1px solid #e9e9eb; }
.questionnaire-steps button { padding: 0 0 12px; border: 0; border-bottom: 2px solid transparent; margin-bottom: -1px; background: none; font-size: 13px; color: #888; cursor: pointer; }
.questionnaire-steps button span { margin-right: 3px; }
.questionnaire-steps button.active { color: #222; border-color: #333; font-weight: 500; }
.questionnaire-fields { min-height: 238px; min-width: 0; border: 0; padding: 0; margin: 0; }
.questionnaire-fields h2 { font-family: inherit; font-size: 16px; font-weight: 500; line-height: 1.6; letter-spacing: 0; outline: none; }
.field-description { margin-top: 7px; margin-bottom: 25px; font-size: 12px; color: #888; }
.two-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
.form-field label { display: block; margin-bottom: 8px; font-size: 13px; }
select, textarea, .custom-subject input, .form-field input { padding: 10px 12px; min-width: 0; border: 1px solid #dedee3; border-radius: 5px; background: #fff; font: inherit; font-size: 13px; }
.form-field select, .form-field input { width: 100%; }
.stage-description { margin-top: 22px; }
.form-field label span, .subject-note-label span { margin-left: 6px; color: #999; font-size: 11px; }
.plain-fieldset { border: 0; padding: 0; margin: 0; min-width: 0; }
.plain-fieldset legend { font-size: 13px; margin-bottom: 15px; padding: 0; font-weight: 500; }
.subject-choices { display: flex; flex-wrap: wrap; gap: 15px 24px; }
.subject-choices label, .checkbox-list label, .level-choices label { display: flex; align-items: center; gap: 9px; font-size: 13px; cursor: pointer; line-height: 1.6; }
input[type="checkbox"], input[type="radio"] { width: 15px; height: 15px; margin: 0; accent-color: #7252bd; flex-shrink: 0; }
.custom-subject { display: flex; gap: 10px; margin-top: 22px; }
.custom-subject input { width: 200px; max-width: 70%; }
.custom-subject button, .secondary-button { padding: 9px 16px; border: 1px solid #dedee3; border-radius: 5px; background: #fff; font-size: 12px; cursor: pointer; }
.custom-subject button:disabled { color: #aaa; cursor: default; }
.subject-fields { min-width: 0; padding: 18px 0 0; margin: 28px 0 0; border: 0; border-top: 1px solid #eee; }
.subject-fields legend { padding: 0 10px 0 0; font-size: 13px; font-weight: 500; line-height: 1.8; overflow-wrap: anywhere; }
.level-choices { display: grid; gap: 10px; }
.subject-note-label { display: block; margin-top: 18px; font-size: 12px; }
.subject-fields textarea { display: block; width: 100%; resize: vertical; margin-top: 8px; min-height: 65px; font-size: 12px; line-height: 1.8; }
.self-report-note { margin-top: 22px; font-size: 12px; color: #888; line-height: 1.8; }
textarea::placeholder, input::placeholder { color: #aaa; }
.choice-hint { font-size: 12px; color: #888; margin: -5px 0 18px; line-height: 1.8; }
.checkbox-list { display: grid; grid-template-columns: 1fr; gap: 15px; }
.checkbox-list label, .level-choices label { align-items: flex-start; }
.checkbox-list input, .level-choices input { margin-top: 3px; }
.checkbox-list small { display: block; margin-top: 3px; font-size: 12px; color: #888; line-height: 1.7; }
.preference-fieldset + .preference-fieldset { margin-top: 30px; }
.preference-notes { margin-top: 30px; }
.preference-notes label { display: block; font-size: 13px; line-height: 1.8; }
.preference-notes label span { margin-left: 6px; color: #999; font-size: 11px; }
.preference-notes textarea { display: block; width: 100%; margin-top: 10px; resize: vertical; font-size: 12px; line-height: 1.8; }
.preference-notes p { margin-top: 7px; color: #999; font-size: 11px; }
.questionnaire-footer { border-top: 1px solid #e9e9eb; margin-top: 32px; padding-top: 22px; display: flex; align-items: center; justify-content: space-between; gap: 15px; }
.questionnaire-footer > p { font-size: 12px; color: #888; }
.questionnaire-footer > div { display: flex; gap: 10px; }
.primary-button { padding: 10px 20px; border: 1px solid #7252bd; border-radius: 5px; background: #7252bd; color: #fff; font-size: 12px; cursor: pointer; white-space: nowrap; }
.primary-button:hover { background: #6243ac; }
.secondary-button:hover { background: #f6f6f7; }
.local-note { margin-top: 22px; font-size: 11px; color: #999; }
.storage-error { margin-top: 20px; font-size: 12px; color: #b43a3a; line-height: 1.8; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
:is(button, input, select, textarea, a):focus-visible { outline: 2px solid #987dbe; outline-offset: 3px; }
button:disabled { opacity: .6; cursor: wait; }
@media (max-width: 600px) { .questionnaire-header { height: 72px; padding: 0 24px; } .questionnaire-main { margin-top: 28px; } .questionnaire-steps { gap: 24px; } .questionnaire-footer { align-items: flex-start; flex-direction: column; gap: 18px; } .questionnaire-footer > div { align-self: flex-end; } }
@media (max-width: 380px) { .checkbox-list { grid-template-columns: 1fr; } .two-fields { gap: 12px; } }
</style>
