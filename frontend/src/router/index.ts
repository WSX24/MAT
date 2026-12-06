import { createRouter, createWebHistory } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import AuthView from '../views/AuthView.vue'
import CourseDetailView from '../views/CourseDetailView.vue'
import CoursesView from '../views/CoursesView.vue'
import GenerateView from '../views/GenerateView.vue'
import LandingView from '../views/LandingView.vue'
import LessonLearningView from '../views/LessonLearningView.vue'
import ProfileOnboardingView from '../views/ProfileOnboardingView.vue'
import MyProfileView from '../views/MyProfileView.vue'
import { loadCurrentUser } from '../api/accounts'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      name: 'landing',
      component: LandingView,
      meta: { bodyClass: 'landing' },
    },
    {
      path: '/auth',
      name: 'auth',
      component: AuthView,
      meta: { bodyClass: 'auth' },
    },
    {
      path: '/onboarding',
      name: 'onboarding',
      component: ProfileOnboardingView,
      meta: { bodyClass: 'onboarding', title: '完善基本资料', requiresAuth: true },
    },
    {
      path: '/app',
      component: AppShell,
      meta: { bodyClass: 'workspace', requiresAuth: true },
      children: [
        {
          path: 'units/:unitId',
          name: 'app-unit',
          component: LessonLearningView,
          meta: { title: '课堂学习' },
        },
        {
          path: 'profile',
          name: 'app-profile',
          component: MyProfileView,
          meta: { title: '我的档案' },
        },
        {
          path: '',
          redirect: { name: 'app-generate' },
        },
        {
          path: 'generate',
          name: 'app-generate',
          component: GenerateView,
          meta: { title: '生成课堂' },
        },
        {
          path: 'courses',
          name: 'app-courses',
          component: CoursesView,
          meta: { title: '我的课堂' },
        },
        {
          path: 'courses/:id/units/:unitNumber/lessons/:lessonNumber',
          name: 'app-lesson',
          component: LessonLearningView,
          meta: { title: '课堂学习' },
        },
        {
          path: 'courses/:id',
          name: 'app-course-detail',
          component: CourseDetailView,
          meta: { title: '课堂详情' },
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  scrollBehavior(to, _from, savedPosition) {
    if (savedPosition) return savedPosition
    if (to.hash) return { el: to.hash, behavior: 'smooth' }
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  if (!to.meta.requiresAuth) return true
  try {
    if (await loadCurrentUser()) return true
    return { name: 'auth', query: { redirect: to.fullPath } }
  } catch {
    return { name: 'auth', query: { redirect: to.fullPath, service_error: '1' } }
  }
})

window.addEventListener('mat:unauthenticated', () => {
  if (router.currentRoute.value.meta.requiresAuth) {
    void router.replace({ name: 'auth', query: { redirect: router.currentRoute.value.fullPath } })
  }
})

export default router
