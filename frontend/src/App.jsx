import { useCallback, useEffect, useRef, useState } from 'react'
import Sidebar from './components/Sidebar.jsx'
import ChatWindow from './components/ChatWindow.jsx'
import AuthModal from './components/AuthModal.jsx'
import { useAuth } from './context/AuthContext.jsx'
import {
  deleteConversation,
  fetchConversationDetail,
  fetchConversations,
  fetchDocuments,
  fetchHealth,
  renameConversation,
  stopGeneration,
  streamChat,
  streamSummary,
} from './services/api.js'

const EMPTY_FILTERS = {
  doc_type: '',
  major: '',
  year: '',
}

function makeId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

export default function App() {
  const { user, isAuthenticated, logout } = useAuth()

  const [audience, setAudience] = useState('sinh_vien')
  const [filters, setFilters] = useState(EMPTY_FILTERS)
  const [catalog, setCatalog] = useState(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState('')
  const [health, setHealth] = useState(null)

  const [messages, setMessages] = useState([])
  const [isStreaming, setIsStreaming] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [authModalOpen, setAuthModalOpen] = useState(false)

  const [conversations, setConversations] = useState([])
  const [conversationsLoading, setConversationsLoading] = useState(false)
  const [activeConversationId, setActiveConversationId] = useState(null)

  const abortRef = useRef(null)
  const activeJobIdRef = useRef(null)
  const pollTimerRef = useRef(null)

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  const loadBackendData = useCallback(async () => {
    setCatalogLoading(true)
    setCatalogError('')
    try {
      const [docsData, healthData] = await Promise.all([fetchDocuments(), fetchHealth()])
      setCatalog(docsData)
      setHealth(healthData)
    } catch {
      setHealth(null)
      setCatalogError(
        'Không thể kết nối Backend API. Hãy khởi chạy FastAPI ở cổng 8000 rồi bấm tải lại.',
      )
    } finally {
      setCatalogLoading(false)
    }
  }, [])

  const loadConversations = useCallback(async () => {
    if (!isAuthenticated) {
      setConversations([])
      return
    }
    setConversationsLoading(true)
    try {
      const list = await fetchConversations()
      setConversations(Array.isArray(list) ? list : [])
    } catch {
      setConversations([])
    } finally {
      setConversationsLoading(false)
    }
  }, [isAuthenticated])

  useEffect(() => {
    loadBackendData()
    return () => {
      abortRef.current?.abort()
      clearPollTimer()
    }
  }, [loadBackendData, clearPollTimer])

  useEffect(() => {
    if (isAuthenticated && user) {
      if (user.default_audience) {
        setAudience(user.default_audience)
      }
      loadConversations()
    } else {
      setConversations([])
      setActiveConversationId(null)
    }
  }, [isAuthenticated, user, loadConversations])

  const updateAssistantMessage = useCallback((assistantId, updater) => {
    setMessages((prev) =>
      prev.map((msg) => (msg.id === assistantId ? updater(msg) : msg)),
    )
  }, [])

  const runStream = useCallback(
    async ({ userText, runner }) => {
      clearPollTimer()
      abortRef.current?.abort()
      activeJobIdRef.current = null
      const controller = new AbortController()
      abortRef.current = controller

      const userMsg = {
        id: makeId(),
        role: 'user',
        content: userText,
      }
      const assistantId = makeId()
      const placeholderMsg = {
        id: assistantId,
        role: 'assistant',
        content: '',
        mode: '',
        modelUsed: '',
        citations: [],
        isStreaming: true,
        isError: false,
      }

      setMessages((prev) => [...prev, userMsg, placeholderMsg])
      setIsStreaming(true)

      await runner(controller.signal, {
        onMeta: (meta) => {
          if (meta?.job_id) {
            activeJobIdRef.current = meta.job_id
          }
          if (meta?.conversation_id) {
            setActiveConversationId(meta.conversation_id)
            setConversations((prev) => {
              const exists = prev.some((c) => c.id === meta.conversation_id)
              if (exists) return prev
              const nowIso = new Date().toISOString()
              return [
                {
                  id: meta.conversation_id,
                  title: meta.conversation_title || 'Cuộc trò chuyện mới',
                  audience: meta.audience || audience,
                  created_at: nowIso,
                  updated_at: nowIso,
                },
                ...prev,
              ]
            })
          }
          updateAssistantMessage(assistantId, (m) => ({
            ...m,
            mode: meta?.mode || m.mode,
            modelUsed: meta?.model_used || m.modelUsed,
          }))
        },
        onToken: (text) => {
          if (!text) return
          updateAssistantMessage(assistantId, (m) => ({
            ...m,
            content: m.content + text,
          }))
        },
        onCitations: (citations) => {
          updateAssistantMessage(assistantId, (m) => ({
            ...m,
            citations,
          }))
        },
        onTitle: (titleInfo) => {
          if (titleInfo?.conversation_id && titleInfo?.title) {
            setConversations((prev) =>
              prev.map((c) =>
                c.id === titleInfo.conversation_id ? { ...c, title: titleInfo.title } : c,
              ),
            )
          }
        },
        onDone: (doneInfo) => {
          activeJobIdRef.current = null
          if (doneInfo?.conversation_id) {
            setActiveConversationId(doneInfo.conversation_id)
            loadConversations()
          }
          updateAssistantMessage(assistantId, (m) => ({
            ...m,
            mode: doneInfo?.mode || m.mode,
            modelUsed: doneInfo?.model_used || m.modelUsed,
            isStreaming: false,
          }))
        },
        onError: (errMsg) => {
          activeJobIdRef.current = null
          updateAssistantMessage(assistantId, (m) => ({
            ...m,
            content: m.content ? `${m.content}\n\n⚠️ ${errMsg}` : errMsg,
            isError: !m.content,
            isStreaming: false,
          }))
        },
      })

      activeJobIdRef.current = null
      setIsStreaming(false)
      updateAssistantMessage(assistantId, (m) => ({
        ...m,
        isStreaming: false,
      }))
    },
    [audience, clearPollTimer, updateAssistantMessage, loadConversations],
  )

  const handleSendMessage = useCallback(
    (text) => {
      const cleanFilters = {}
      if (filters.doc_type) cleanFilters.doc_type = filters.doc_type
      if (filters.major) cleanFilters.major = filters.major
      if (filters.year) cleanFilters.year = filters.year

      // Nếu là khách (chưa đăng nhập), gửi kèm tối đa 6 tin nhắn gần nhất để dùng Multi-turn RAG
      const guestHistory = !isAuthenticated
        ? messages
            .filter((m) => !m.isError && !m.isStreaming && m.content?.trim())
            .slice(-6)
            .map((m) => ({ role: m.role, content: m.content }))
        : undefined

      runStream({
        userText: text,
        runner: (signal, callbacks) =>
          streamChat(
            {
              query: text,
              mode: 'auto',
              audience,
              filters: Object.keys(cleanFilters).length > 0 ? cleanFilters : null,
              conversation_id: isAuthenticated ? activeConversationId : null,
              history: guestHistory && guestHistory.length > 0 ? guestHistory : null,
            },
            { ...callbacks, signal },
          ),
      })
    },
    [audience, filters, isAuthenticated, activeConversationId, messages, runStream],
  )

  const handleQuickSummary = useCallback(
    (doc) => {
      const audienceLabel = audience === 'hoc_sinh_12' ? 'Học sinh lớp 12' : 'Sinh viên VKU'
      const promptText = `Tóm tắt nhanh tài liệu "${doc.title}" (dành cho ${audienceLabel})`

      runStream({
        userText: promptText,
        runner: (signal, callbacks) =>
          streamSummary(
            {
              source_file: doc.source_file,
              audience,
              user_request: promptText,
              conversation_id: isAuthenticated ? activeConversationId : null,
            },
            { ...callbacks, signal },
          ),
      })
    },
    [audience, isAuthenticated, activeConversationId, runStream],
  )

  const handleSelectConversation = useCallback(
    async (conversationId) => {
      clearPollTimer()
      abortRef.current?.abort()
      setIsStreaming(false)
      try {
        const detail = await fetchConversationDetail(conversationId)
        setActiveConversationId(detail.id)
        if (detail.audience) {
          setAudience(detail.audience)
        }
        const loadedMessages = (detail.messages || []).map((m) => ({
          id: String(m.id),
          role: m.role,
          content: m.content,
          mode: m.mode || '',
          modelUsed: m.model_used || '',
          citations: m.citations || [],
          isStreaming: false,
          isError: false,
        }))

        if (detail.is_generating) {
          loadedMessages.push({
            id: `bg-pending-${detail.id}`,
            role: 'assistant',
            content: '',
            mode: 'qa',
            modelUsed: '',
            citations: [],
            isStreaming: true,
            isError: false,
          })
          setMessages(loadedMessages)
          pollTimerRef.current = setTimeout(() => {
            handleSelectConversation(conversationId)
          }, 2000)
        } else {
          setMessages(loadedMessages)
          setConversations((prev) =>
            prev.map((c) => (c.id === detail.id ? { ...c, title: detail.title } : c)),
          )
        }
      } catch {
        // ignore load error
      }
    },
    [clearPollTimer],
  )

  const handleRenameConversation = useCallback(async (conversationId, newTitle) => {
    try {
      const updated = await renameConversation(conversationId, newTitle)
      setConversations((prev) =>
        prev.map((c) =>
          c.id === conversationId
            ? { ...c, title: updated.title, updated_at: updated.updated_at }
            : c,
        ),
      )
    } catch {
      // ignore rename error
    }
  }, [])

  const handleDeleteConversation = useCallback(
    async (conversationId) => {
      try {
        await deleteConversation(conversationId)
        setConversations((prev) => prev.filter((c) => c.id !== conversationId))
        if (activeConversationId === conversationId) {
          clearPollTimer()
          setActiveConversationId(null)
          setMessages([])
        }
      } catch {
        // ignore delete error
      }
    },
    [activeConversationId, clearPollTimer],
  )

  const handleStopStreaming = useCallback(() => {
    const jobId = activeJobIdRef.current
    if (isAuthenticated && jobId) {
      stopGeneration(jobId)
    }
    activeJobIdRef.current = null
    abortRef.current?.abort()
    setIsStreaming(false)
    setMessages((prev) =>
      prev.map((m) => (m.isStreaming ? { ...m, isStreaming: false } : m)),
    )
  }, [isAuthenticated])

  const handleNewChat = useCallback(() => {
    clearPollTimer()
    abortRef.current?.abort()
    setIsStreaming(false)
    setActiveConversationId(null)
    setMessages([])
  }, [clearPollTimer])

  const handleLogout = useCallback(() => {
    clearPollTimer()
    abortRef.current?.abort()
    setIsStreaming(false)
    logout()
    setActiveConversationId(null)
    setConversations([])
    setMessages([])
  }, [clearPollTimer, logout])

  return (
    <div className="h-screen w-screen overflow-hidden flex bg-slate-50">
      <Sidebar
        user={user}
        isAuthenticated={isAuthenticated}
        onOpenAuth={() => setAuthModalOpen(true)}
        onLogout={handleLogout}
        conversations={conversations}
        conversationsLoading={conversationsLoading}
        activeConversationId={activeConversationId}
        onSelectConversation={handleSelectConversation}
        onRenameConversation={handleRenameConversation}
        onDeleteConversation={handleDeleteConversation}
        audience={audience}
        onChangeAudience={setAudience}
        filters={filters}
        onChangeFilters={setFilters}
        onClearFilters={() => setFilters(EMPTY_FILTERS)}
        catalog={catalog}
        catalogLoading={catalogLoading}
        catalogError={catalogError}
        health={health}
        isStreaming={isStreaming}
        onQuickSummary={handleQuickSummary}
        onNewChat={handleNewChat}
        onReloadCatalog={loadBackendData}
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
      />

      <ChatWindow
        messages={messages}
        audience={audience}
        filters={filters}
        isStreaming={isStreaming}
        onSendMessage={handleSendMessage}
        onStopStreaming={handleStopStreaming}
        onOpenSidebar={() => setSidebarOpen(true)}
        onClearFilters={() => setFilters(EMPTY_FILTERS)}
      />

      <AuthModal
        isOpen={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        onSuccess={(profile) => {
          if (profile?.default_audience) {
            setAudience(profile.default_audience)
          }
        }}
      />
    </div>
  )
}
