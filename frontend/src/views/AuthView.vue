<script setup lang="ts">
import { ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { loginAccount, registerAccount } from '../api/accounts'

const router = useRouter()
const route = useRoute()
const activeTab = ref<'login' | 'register'>(route.query.mode === 'register' ? 'register' : 'login')
const loginEmail = ref('')
const loginPassword = ref('')
const registerEmail = ref('')
const registerPassword = ref('')
const registerPasswordConfirm = ref('')
const formMessage = ref(route.query.service_error ? '无法连接账号服务，请确认 backend 已启动后重试。' : '')
const busy = ref(false)
watch(activeTab, () => { formMessage.value = '' })

async function submitLogin() {
  if (busy.value) return
  busy.value = true
  formMessage.value = ''
  try {
    await loginAccount(loginEmail.value, loginPassword.value)
    loginPassword.value = ''
    const redirect = route.query.redirect
    await router.push(typeof redirect === 'string' && /^\/(?:app(?:\/|$)|onboarding(?:[?#]|$))/.test(redirect)
      ? redirect : { name: 'app-generate' })
  } catch (error) {
    formMessage.value = error instanceof Error ? error.message : '登录失败，请重试。'
  } finally { busy.value = false }
}

async function submitRegistration() {
  if (busy.value) return
  if (registerPassword.value !== registerPasswordConfirm.value) {
    formMessage.value = '两次密码不一致，请再确认一下。'
    return
  }
  busy.value = true
  formMessage.value = ''
  try {
    await registerAccount({ email: registerEmail.value, password: registerPassword.value, password_confirm: registerPasswordConfirm.value })
    registerPassword.value = ''
    registerPasswordConfirm.value = ''
    await router.push({ name: 'onboarding' })
  } catch (error) {
    formMessage.value = error instanceof Error ? error.message : '注册失败，请重试。'
  } finally { busy.value = false }
}
</script>

<template>
  <div class="shell-simple">
    <section class="auth-side">
      <RouterLink class="brand" to="/">
        <span class="brand-mark" aria-hidden="true">
          <svg class="icon icon-lg" viewBox="0 0 24 24">
            <rect x="5.5" y="3.5" width="13" height="11" rx="4.5" />
            <path d="M9 8.5h.01M15 8.5h.01M9.5 17.5h5M12 14.5v3M4 18.5h16" />
          </svg>
        </span>
        <span class="brand-name">智塾<small>AI TEACHING PLATFORM</small></span>
      </RouterLink>

      <div class="auth-headline">
        <h1>回到你的课堂<br>专属学习团队已经就位</h1>
        <p>和智能教师对话，打造你的个性化课堂。完整的教学周期，配套习题，学情跟踪，错题归纳</p>
        <div class="auth-facts">
          <div class="auth-fact"><span class="k">T</span>教师 · 大纲与任务</div>
          <div class="auth-fact"><span class="k">A</span>助教 · 批改与学情报告</div>
          <div class="auth-fact"><span class="k">Q</span>答疑 · 错题库与同类型题</div>
          <div class="auth-fact"><span class="k">C</span>督学 · 复习计划与简报</div>
        </div>
      </div>

      <div class="auth-mini" aria-hidden="true">
        <img
          src="/prototype-assets/robot-auth.png"
          alt=""
          width="359"
          height="573"
          decoding="async"
        >
      </div>
      <div class="auth-foot">智塾 · MMXXVI</div>
    </section>

    <section class="auth-main">
      <div class="auth-card">
        <div class="tabs" role="tablist" aria-label="登录或注册">
          <button
            class="tab"
            type="button"
            role="tab"
            :aria-selected="activeTab === 'login'"
            :disabled="busy"
            @click="activeTab = 'login'"
          >登录</button>
          <button
            class="tab"
            type="button"
            role="tab"
            :aria-selected="activeTab === 'register'"
            :disabled="busy"
            @click="activeTab = 'register'"
          >注册</button>
        </div>

        <section v-if="activeTab === 'login'" role="tabpanel">
          <h2>欢迎回来</h2>
          <p class="sub">使用邮箱和密码登录，继续你的学习。</p>
          <form class="auth-form" @submit.prevent="submitLogin">
            <div class="field">
              <label for="loginEmail" style="font-weight: bold;">邮箱：</label>
              <input id="loginEmail" v-model="loginEmail" type="email" autocomplete="email" placeholder="you@example.com" required>
            </div>
            <div class="field">
              <label for="loginPassword" style="font-weight: bold;">密码：</label>
              <input id="loginPassword" v-model="loginPassword" type="password" autocomplete="current-password" placeholder="8～64 个字符" minlength="8" maxlength="64" required>
            </div>
            <div class="auth-actions">
              <button class="btn btn-primary btn-lg btn-block" type="submit" :disabled="busy">{{ busy ? '登录中…' : '进入课堂' }}</button>
            </div>
            <p v-if="formMessage" class="auth-form-error" role="alert">{{ formMessage }}</p>
          </form>
        </section>

        <section v-else role="tabpanel">
          <h2>创建账号</h2>
          <p class="sub">先创建你的学习身份，再认识一下彼此</p>
          <form class="auth-form" @submit.prevent="submitRegistration">
            
            <div class="field">
              <label for="regEmail" style="font-weight: bold;">邮箱：</label>
              <input id="regEmail" v-model="registerEmail" type="email" placeholder="you@example.com" autocomplete="email" required>
            </div>
            <div class="field">
              <label for="regPassword" style="font-weight: bold;">密码：</label>
              <input id="regPassword" v-model="registerPassword" type="password" placeholder="8～64 个字符" autocomplete="new-password" minlength="8" maxlength="64" required>
              <p class="field-hint">8～64 个字符，不限制字符组合</p>
            </div>
            <div class="field">
              <label for="regPasswordConfirm" style="font-weight: bold;">确认密码：</label>
              <input id="regPasswordConfirm" v-model="registerPasswordConfirm" type="password" placeholder="再次输入密码" autocomplete="new-password" maxlength="64" required>
            </div>
            <div class="auth-actions">
              <button class="btn btn-primary btn-lg btn-block" type="submit" :disabled="busy">{{ busy ? '注册中…' : '注册，下一步' }}</button>
            </div>
            <p v-if="formMessage" class="auth-form-error" role="alert">{{ formMessage }}</p>
          </form>
        </section>
        <div class="auth-preview-links">
          <span>邮箱直接注册，无需验证码。注册后可选填基本资料。</span>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.auth-preview-links { display: grid; gap: 12px; margin-top: 24px; padding-top: 20px; border-top: 1px solid var(--border); font-size: 12px; color: var(--muted); }
.auth-preview-links a { color: var(--accent); width: fit-content; }
.auth-preview-links a:hover { text-decoration: underline; }
</style>
