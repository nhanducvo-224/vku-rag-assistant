const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const TOKEN_STORAGE_KEY = 'vku_rag_auth_token'

export const DOC_TYPE_LABELS = {
  ctdt: 'Chương trình đào tạo (CTĐT)',
  quy_che: 'Quy chế / Quy định',
  thong_bao: 'Thông báo',
}

export function formatDocType(docType) {
  if (!docType) return 'Khác'
  return DOC_TYPE_LABELS[docType] || docType
}

export function getStoredToken() {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

export function setStoredToken(token) {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token)
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY)
    }
  } catch {
    // ignore storage errors
  }
}

export function clearStoredToken() {
  setStoredToken('')
}

function buildHeaders(extra = {}, explicitToken = null) {
  const token = explicitToken !== null ? explicitToken : getStoredToken()
  const headers = { ...extra }
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }
  return headers
}

async function parseErrorDetail(res, fallback) {
  try {
    const data = await res.json()
    if (typeof data?.detail === 'string') return data.detail
    if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
      return data.detail[0].msg
    }
  } catch {
    // ignore
  }
  return fallback
}

// ------------------------------------------------------------------ Health/Docs
export async function fetchHealth() {
  const res = await fetch(`${API_BASE_URL}/api/health`)
  if (!res.ok) {
    throw new Error(`Không thể kiểm tra trạng thái server (HTTP ${res.status})`)
  }
  return res.json()
}

export async function fetchDocuments() {
  const res = await fetch(`${API_BASE_URL}/api/documents`)
  if (!res.ok) {
    throw new Error(`Không thể tải danh mục tài liệu (HTTP ${res.status})`)
  }
  return res.json()
}

// ------------------------------------------------------------------------ Auth
export async function registerUser({ email, password, full_name, default_audience }) {
  const res = await fetch(`${API_BASE_URL}/api/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password, full_name, default_audience }),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Đăng ký thất bại. Vui lòng thử lại.'))
  }
  return res.json()
}

export async function loginUser({ email, password }) {
  const res = await fetch(`${API_BASE_URL}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Đăng nhập thất bại. Vui lòng kiểm tra lại.'))
  }
  return res.json()
}

export async function fetchCurrentUser(token = null) {
  const res = await fetch(`${API_BASE_URL}/api/auth/me`, {
    headers: buildHeaders({}, token),
  })
  if (!res.ok) {
    const err = new Error(await parseErrorDetail(res, 'Phiên đăng nhập đã hết hạn.'))
    err.status = res.status
    throw err
  }
  return res.json()
}

// --------------------------------------------------------------- Conversations
export async function fetchConversations() {
  const res = await fetch(`${API_BASE_URL}/api/conversations`, {
    headers: buildHeaders(),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Không thể tải lịch sử trò chuyện.'))
  }
  return res.json()
}

export async function fetchConversationDetail(conversationId) {
  const res = await fetch(`${API_BASE_URL}/api/conversations/${encodeURIComponent(conversationId)}`, {
    headers: buildHeaders(),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Không thể tải nội dung cuộc trò chuyện.'))
  }
  return res.json()
}

export async function renameConversation(conversationId, title) {
  const res = await fetch(`${API_BASE_URL}/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: 'PATCH',
    headers: buildHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ title }),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Không thể đổi tên cuộc trò chuyện.'))
  }
  return res.json()
}

export async function deleteConversation(conversationId) {
  const res = await fetch(`${API_BASE_URL}/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: 'DELETE',
    headers: buildHeaders(),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Không thể xóa cuộc trò chuyện.'))
  }
  return res.json()
}

export async function stopGeneration(jobId) {
  if (!jobId) return null
  try {
    const res = await fetch(`${API_BASE_URL}/api/chat/stop/${encodeURIComponent(jobId)}`, {
      method: 'POST',
      headers: buildHeaders(),
    })
    return res.ok ? res.json() : null
  } catch {
    return null
  }
}

// ----------------------------------------------------------------- SSE Streams
async function consumeSSE(url, payload, { onMeta, onToken, onCitations, onTitle, onDone, onError, signal } = {}) {
  let response
  try {
    response = await fetch(url, {
      method: 'POST',
      headers: buildHeaders({
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      }),
      body: JSON.stringify(payload),
      signal,
    })
  } catch (err) {
    if (err.name === 'AbortError') {
      return
    }
    const friendly =
      'Không thể kết nối tới Backend API (http://127.0.0.1:8000). Vui lòng kiểm tra xem server FastAPI đã được khởi chạy chưa.'
    onError?.(friendly)
    return
  }

  if (!response.ok) {
    const detail = await parseErrorDetail(response, `Lỗi máy chủ (HTTP ${response.status})`)
    onError?.(detail)
    return
  }

  if (!response.body) {
    onError?.('Trình duyệt không hỗ trợ đọc luồng phản hồi (ReadableStream).')
    return
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  const dispatchBlock = (rawBlock) => {
    const lines = rawBlock.split(/\r?\n/)
    let eventName = 'message'
    const dataLines = []

    for (const line of lines) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim()
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim())
      }
    }

    if (dataLines.length === 0) return
    const rawData = dataLines.join('\n')
    let parsed = rawData
    try {
      parsed = JSON.parse(rawData)
    } catch {
      // keep raw text
    }

    switch (eventName) {
      case 'meta':
        onMeta?.(parsed)
        break
      case 'token':
        onToken?.(parsed?.text ?? '')
        break
      case 'citations':
        onCitations?.(Array.isArray(parsed) ? parsed : [])
        break
      case 'title':
        onTitle?.(parsed)
        break
      case 'done':
        onDone?.(parsed)
        break
      case 'error':
        onError?.(parsed?.message || 'Đã xảy ra lỗi khi sinh câu trả lời.')
        break
      default:
        break
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const parts = buffer.split(/\r?\n\r?\n/)
      buffer = parts.pop() || ''
      for (const block of parts) {
        if (block.trim()) {
          dispatchBlock(block)
        }
      }
    }
    if (buffer.trim()) {
      dispatchBlock(buffer)
    }
  } catch (err) {
    if (err.name === 'AbortError') {
      return
    }
    onError?.('Kết nối bị gián đoạn trong khi nhận câu trả lời. Vui lòng thử lại.')
  } finally {
    reader.releaseLock()
  }
}

export function streamChat(payload, callbacks) {
  return consumeSSE(`${API_BASE_URL}/api/chat/stream`, payload, callbacks)
}

export function streamSummary(payload, callbacks) {
  return consumeSSE(`${API_BASE_URL}/api/summary`, { ...payload, stream: true }, callbacks)
}
