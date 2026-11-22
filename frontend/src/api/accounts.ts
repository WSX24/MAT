import { shallowRef } from 'vue'
import { apiRequest, clearCsrf, ApiError } from './client'

export interface User { id: string; email: string; created_at: string }
interface AuthResponse { user: User; expires_at: string }
export const currentUser = shallowRef<User | null>(null)
let loading: Promise<User | null> | null = null

export async function registerAccount(details: { email: string; password: string; password_confirm: string }) {
  const result = await apiRequest<AuthResponse>('/auth/register', 'POST', details)
  currentUser.value = result.user
  return result
}

export async function loginAccount(email: string, password: string) {
  const result = await apiRequest<AuthResponse>('/auth/login', 'POST', { email, password })
  currentUser.value = result.user
  return result
}

export function loadCurrentUser(): Promise<User | null> {
  if (!loading) loading = apiRequest<AuthResponse>('/auth/me').then((result) => {
    currentUser.value = result.user
    return result.user
  }).catch((error) => {
    if (error instanceof ApiError && error.status === 401) { currentUser.value = null; return null }
    throw error
  }).finally(() => { loading = null })
  return loading
}

export async function logoutAccount() {
  await apiRequest<void>('/auth/logout', 'POST', {})
  currentUser.value = null
  clearCsrf()
}

window.addEventListener('mat:unauthenticated', () => { currentUser.value = null; clearCsrf() })
