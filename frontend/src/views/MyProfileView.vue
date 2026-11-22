<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import SubjectAbilityTable from '../components/SubjectAbilityTable.vue'
import { currentUser } from '../api/accounts'
import { fetchProfile } from '../api/profiles'
import { type StudentProfile } from '../data/studentProfile'
import { interactionOptions, paceOptions } from '../data/profileQuestionnaire'

const profile = ref<StudentProfile | null>(null)
const loading = ref(true)
const loadError = ref('')
const activeTab = ref<'basic' | 'records'>('basic')
const pace = computed(() => paceOptions.find((option) => option.value === profile.value?.teaching_pace))
const interaction = computed(() => interactionOptions.find((option) => option.value === profile.value?.interaction_frequency))

async function load() {
  loading.value = true
  loadError.value = ''
  try { profile.value = await fetchProfile() }
  catch (error) { loadError.value = error instanceof Error ? error.message : '资料读取失败，请重试。' }
  finally { loading.value = false }
}
onMounted(load)
</script>

<template>
  <div class="my-profile">
    <header class="profile-heading">
      <div><h1>我的档案</h1><p>管理基本资料与学习偏好，查看自己的学习记录。</p></div>
      <RouterLink class="edit-profile-link" :to="{ name: 'onboarding', query: { mode: 'edit' } }">编辑基本资料</RouterLink>
    </header>

    <nav class="profile-tabs" aria-label="档案内容">
      <button type="button" :class="{ active: activeTab === 'basic' }" :aria-pressed="activeTab === 'basic'" @click="activeTab = 'basic'">基本资料</button>
      <button type="button" :class="{ active: activeTab === 'records' }" :aria-pressed="activeTab === 'records'" @click="activeTab = 'records'">学习记录</button>
    </nav>

    <p v-if="loading" class="profile-note" role="status">正在读取你的档案…</p>
    <p v-else-if="loadError" class="profile-note" role="alert">{{ loadError }} <button type="button" class="edit-profile-link" @click="load">重新读取</button></p>
    <template v-else-if="activeTab === 'basic' && profile">
      <section class="profile-section" aria-label="基本信息">
        <h2>基本信息</h2>
        <dl class="profile-fields">
          <div><dt>邮箱</dt><dd>{{ currentUser?.email || '未设置' }}</dd></div>
          <div><dt>学段</dt><dd>{{ profile.stage || '未填写' }}</dd></div>
          <div v-if="profile.stage === '其他'"><dt>阶段说明</dt><dd>{{ profile.stage_description || '未填写' }}</dd></div>
          <div v-else><dt>年级</dt><dd>{{ profile.grade || '未填写' }}</dd></div>
        </dl>
      </section>

      <section class="profile-section" aria-label="分科学习基础">
        <h2>学习基础</h2>
        <p v-if="profile.subject_profiles.length" class="profile-self-report">以下为你填写的基础描述，不是系统测评结果。</p>
        <p v-if="!profile.subject_profiles.length" class="profile-empty-text">还没有填写科目与学习基础。</p>
        <div v-for="subject in profile.subject_profiles" :key="subject.subject" class="profile-subject">
          <div><strong>{{ subject.subject }}</strong><span>{{ subject.level || '基础未填写' }}</span></div>
          <p v-if="subject.description">{{ subject.description }}</p>
          <SubjectAbilityTable :subject="subject.subject" :ratings="subject.ability_ratings" readonly />
        </div>
      </section>

      <section class="profile-section" aria-label="学习偏好">
        <h2>学习偏好</h2>
        <dl class="profile-fields">
          <div><dt>讲解方式</dt><dd>{{ profile.teaching_preferences.join('、') || '未填写' }}</dd></div>
          <div><dt>课件呈现</dt><dd>{{ profile.presentation_preferences.join('、') || '未填写' }}</dd></div>
          <div><dt>讲解节奏</dt><dd>{{ pace?.label || '未填写' }}<small v-if="pace">{{ pace.description }}</small></dd></div>
          <div><dt>课堂互动</dt><dd>{{ interaction?.label || '未填写' }}<small v-if="interaction">{{ interaction.description }}</small></dd></div>
          <div><dt>巩固方式</dt><dd>{{ profile.reinforcement_preferences.join('、') || '未填写' }}</dd></div>
          <div><dt>其他讲课习惯</dt><dd class="preference-notes-text">{{ profile.preference_notes.trim() || '未填写' }}</dd></div>
        </dl>
      </section>
      <p class="profile-note">资料可以随时补充。修改偏好不会替换已经生成的课件。</p>
    </template>

    <section v-else class="profile-records" aria-label="学习记录与统计">
      <div class="profile-stats">
        <div><span>学习时长</span><strong>—</strong></div>
        <div><span>已完成小节</span><strong>—</strong></div>
        <div><span>课堂提问</span><strong>—</strong></div>
      </div>
      <div class="profile-records-empty">
        <h2>暂无学习记录</h2>
        <p>完成课堂后，可以在这里查看学习记录和课堂报告。</p>
        <RouterLink :to="{ name: 'app-courses' }">查看我的课堂 →</RouterLink>
      </div>
    </section>
    <p class="profile-preview-note">基本资料已关联当前账号。课堂学习记录将在后续接入。</p>
  </div>
</template>

<style scoped>
.my-profile { max-width: 880px; padding: 8px 0 40px; margin: 0 auto; }
.profile-heading { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
.profile-heading h1 { font-size: 25px; font-weight: 600; }
.profile-heading p { margin-top: 10px; color: #888; font-size: 13px; line-height: 1.8; }
.edit-profile-link { flex-shrink: 0; padding: 9px 15px; border: 1px solid #dddde3; border-radius: 5px; font-size: 12px; }
.edit-profile-link:hover { background: #f7f7f8; }
.profile-tabs { display: flex; gap: 28px; border-bottom: 1px solid #e8e8ec; margin-top: 30px; }
.profile-tabs button { padding: 0 0 12px; margin-bottom: -1px; border: 0; border-bottom: 2px solid transparent; background: none; color: #888; font-size: 13px; cursor: pointer; }
.profile-tabs button.active { color: #222; border-color: #333; }
.profile-section { padding: 27px 0; border-bottom: 1px solid #eeeef1; }
.profile-section h2 { font-size: 14px; font-weight: 600; margin-bottom: 20px; }
.profile-fields { display: grid; gap: 17px; }
.profile-fields > div { display: grid; grid-template-columns: 105px minmax(0, 1fr); gap: 12px; font-size: 13px; line-height: 1.8; }
.profile-fields dt { color: #888; }
.profile-fields dd { overflow-wrap: anywhere; }
.profile-fields dd small { display: block; margin-top: 4px; font-size: 12px; color: #888; line-height: 1.8; }
.preference-notes-text { white-space: pre-wrap; }
.profile-empty-text, .profile-note { color: #888; font-size: 12px; line-height: 1.8; }
.profile-self-report { color: #888; font-size: 12px; line-height: 1.8; margin-bottom: 17px; }
.profile-note { margin-top: 22px; }
.profile-subject + .profile-subject { margin-top: 19px; }
.profile-subject > div { display: flex; flex-wrap: wrap; gap: 7px 20px; font-size: 13px; }
.profile-subject strong { font-weight: 500; min-width: 45px; overflow-wrap: anywhere; }
.profile-subject span { color: #888; overflow-wrap: anywhere; }
.profile-subject p { margin-top: 7px; font-size: 12px; color: #777; white-space: pre-wrap; overflow-wrap: anywhere; }
.profile-stats { display: grid; grid-template-columns: repeat(3, 1fr); padding: 30px 0; border-bottom: 1px solid #eeeef1; }
.profile-stats span { display: block; font-size: 12px; color: #888; }
.profile-stats strong { display: block; margin-top: 12px; font-size: 21px; font-weight: 500; color: #aaa; }
.profile-records-empty { padding: 65px 10px; text-align: center; }
.profile-records-empty h2 { font-size: 15px; font-weight: 500; }
.profile-records-empty p { margin-top: 10px; font-size: 12px; color: #888; line-height: 1.8; }
.profile-records-empty a { display: inline-block; margin-top: 20px; color: #7252bd; font-size: 12px; }
.profile-preview-note { margin-top: 28px; color: #999; font-size: 11px; }
:is(button, a):focus-visible { outline: 2px solid #987dbe; outline-offset: 4px; }
@media (max-width: 600px) { .profile-heading { align-items: flex-start; flex-direction: column; gap: 16px; } .profile-heading h1 { font-size: 23px; } .profile-fields > div { grid-template-columns: 75px minmax(0, 1fr); } .profile-stats { gap: 15px; } }
</style>
