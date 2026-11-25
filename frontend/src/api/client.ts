export class ApiError extends Error {
  status: number
  code: string
  fieldErrors: Record<string, string[]>
  constructor(status: number, code: string, message: string, fieldErrors: Record<string, string[]> = {}) {
    super(Object.values(fieldErrors).flat()[0] || message)
    this.status = status
    this.code = code
    this.fieldErrors = fieldErrors
  }
}

let csrfToken: string | null = null
export function clearCsrf() { csrfToken = null }

async function decode(response: Response) {
  if (response.status === 204) return undefined
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && data?.code === 'unauthenticated') {
      window.dispatchEvent(new Event('mat:unauthenticated'))
    }
    throw new ApiError(response.status, data?.code || 'request_failed', data?.message || '请求失败，请稍后重试', data?.field_errors || {})
  }
  if (!data) throw new ApiError(response.status, 'invalid_response', '服务器响应格式异常')
  if (typeof data.csrf_token === 'string') csrfToken = data.csrf_token
  return data
}

async function fetchCsrf() {
  const response = await fetch('/api/v1/auth/csrf', { credentials: 'same-origin', cache: 'no-store' })
  await decode(response)
}

export async function apiRequest<T>(path: string, method = 'GET', body?: unknown, headers: Record<string, string> = {}, signal?: AbortSignal): Promise<T> {
  try {
    const write = method !== 'GET'
    if (write && !csrfToken) await fetchCsrf()
    const send = () => fetch('/api/v1' + path, {
      method, credentials: 'same-origin', cache: 'no-store',
      ...(signal ? { signal } : {}),
      headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers, ...(write ? { 'X-CSRF-Token': csrfToken! } : {}) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
    let response = await send()
    // CSRF rejection happens before mutation. Refresh once after another tab rotated it.
    if (write && response.status === 403) {
      const error = await response.clone().json().catch(() => null)
      if (error?.code === 'csrf_invalid') { await fetchCsrf(); response = await send() }
    }
    return await decode(response) as T
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    if (error instanceof ApiError) throw error
    throw new ApiError(0, 'network_error', '无法连接账号服务，请确认 backend 已启动')
  }
}
