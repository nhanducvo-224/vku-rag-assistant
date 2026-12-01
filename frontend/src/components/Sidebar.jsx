import { useState } from 'react'
import {
  GraduationCap,
  Users,
  PlusCircle,
  Filter,
  FileText,
  Sparkles,
  RefreshCw,
  X,
  Database,
  History,
  Trash2,
  LogIn,
  LogOut,
  MessageSquare,
  ExternalLink,
  Pencil,
  Check,
} from 'lucide-react'
import { formatDocType } from '../services/api.js'

function formatVietnamTime(isoStr) {
  if (!isoStr) return ''
  const raw = String(isoStr).trim()
  const hasTz = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw)
  const date = new Date(hasTz ? raw : `${raw}Z`)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('vi-VN', {
    timeZone: 'Asia/Ho_Chi_Minh',
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export default function Sidebar({
  user,
  isAuthenticated,
  onOpenAuth,
  onLogout,
  conversations,
  conversationsLoading,
  activeConversationId,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
  audience,
  onChangeAudience,
  filters,
  onChangeFilters,
  onClearFilters,
  catalog,
  catalogLoading,
  catalogError,
  health,
  isStreaming,
  onQuickSummary,
  onNewChat,
  onReloadCatalog,
  isOpen,
  onClose,
}) {
  const [activeTab, setActiveTab] = useState('docs') // 'docs' | 'history'
  const [editingId, setEditingId] = useState(null)
  const [editingTitle, setEditingTitle] = useState('')

  const startEditing = (conv) => {
    setEditingId(conv.id)
    setEditingTitle(conv.title || '')
  }

  const cancelEditing = () => {
    setEditingId(null)
    setEditingTitle('')
  }

  const submitEditing = async (convId) => {
    const trimmed = editingTitle.trim()
    if (!trimmed) {
      cancelEditing()
      return
    }
    await onRenameConversation?.(convId, trimmed)
    cancelEditing()
  }

  const docs = catalog?.documents || []
  const docTypes = catalog?.doc_types || []
  const majors = catalog?.majors || []
  const years = catalog?.years || []

  const filteredDocs = docs.filter((doc) => {
    if (filters.doc_type && doc.doc_type !== filters.doc_type) return false
    if (filters.major && doc.major !== filters.major) return false
    if (filters.year && doc.year !== filters.year) return false
    return true
  })

  const hasActiveFilters = Boolean(filters.doc_type || filters.major || filters.year)
  const effectiveTab = isAuthenticated ? activeTab : 'docs'

  const sidebarContent = (
    <aside className="w-80 max-w-[85vw] h-full bg-white border-r border-slate-200 flex flex-col">
      {/* Brand header */}
      <div className="px-4 py-4 bg-[#0f2557] text-white flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-white/10 border border-white/20 flex items-center justify-center font-extrabold text-sm tracking-tight">
            <span className="text-red-400">V</span>
            <span className="text-amber-400">K</span>
            <span className="text-sky-300">U</span>
          </div>
          <div>
            <div className="text-sm font-bold leading-tight">VKU RAG Assistant</div>
            <div className="text-[11px] text-blue-200">ĐH CNTT &amp; TT Việt - Hàn</div>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="lg:hidden p-1.5 rounded-lg text-blue-100 hover:bg-white/10 cursor-pointer"
          aria-label="Đóng thanh bên"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      {/* New chat button */}
      <div className="p-3 border-b border-slate-200 shrink-0 space-y-2.5">
        <button
          type="button"
          onClick={() => {
            onNewChat()
            onClose()
          }}
          className="w-full inline-flex items-center justify-center gap-2 px-3.5 py-2.5 rounded-xl bg-[#ea580c] hover:bg-[#c2410c] text-white text-sm font-semibold shadow-xs transition-colors cursor-pointer"
        >
          <PlusCircle className="w-4 h-4" />
          <span>Cuộc trò chuyện mới</span>
        </button>

        {/* Compact tab switcher when logged in */}
        {isAuthenticated && (
          <div className="grid grid-cols-2 gap-1 p-1 rounded-xl bg-slate-100">
            <button
              type="button"
              onClick={() => setActiveTab('history')}
              className={`py-1.5 px-2 rounded-lg text-xs font-semibold inline-flex items-center justify-center gap-1.5 transition-all cursor-pointer ${
                effectiveTab === 'history'
                  ? 'bg-white text-[#0f2557] shadow-xs'
                  : 'text-slate-600 hover:text-slate-800'
              }`}
            >
              <History className="w-3.5 h-3.5" />
              <span>Lịch sử ({conversations.length})</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('docs')}
              className={`py-1.5 px-2 rounded-lg text-xs font-semibold inline-flex items-center justify-center gap-1.5 transition-all cursor-pointer ${
                effectiveTab === 'docs'
                  ? 'bg-white text-[#0f2557] shadow-xs'
                  : 'text-slate-600 hover:text-slate-800'
              }`}
            >
              <FileText className="w-3.5 h-3.5" />
              <span>Tài liệu &amp; Lọc</span>
            </button>
          </div>
        )}
      </div>

      {/* Scrollable body */}
      <div className="flex-1 overflow-y-auto p-3.5 space-y-5">
        {effectiveTab === 'history' ? (
          <section>
            <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">
              Lịch sử trò chuyện
            </div>

            {conversationsLoading ? (
              <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-500 text-center">
                Đang tải lịch sử...
              </div>
            ) : conversations.length === 0 ? (
              <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-500 text-center leading-relaxed">
                Chưa có cuộc trò chuyện nào được lưu. Hãy đặt câu hỏi đầu tiên!
              </div>
            ) : (
              <div className="space-y-1.5">
                {conversations.map((conv) => {
                  const isActive = conv.id === activeConversationId
                  const isEditing = editingId === conv.id
                  return (
                    <div
                      key={conv.id}
                      className={`group flex items-center gap-1.5 p-2.5 rounded-xl border transition-all ${
                        isActive
                          ? 'bg-blue-50 border-[#0f2557]/40 text-[#0f2557]'
                          : 'bg-slate-50/70 border-slate-200 text-slate-700 hover:bg-white hover:border-slate-300'
                      }`}
                    >
                      {isEditing ? (
                        <div className="flex-1 min-w-0 flex items-center gap-1">
                          <input
                            type="text"
                            autoFocus
                            value={editingTitle}
                            onChange={(e) => setEditingTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') submitEditing(conv.id)
                              if (e.key === 'Escape') cancelEditing()
                            }}
                            className="flex-1 min-w-0 text-xs px-2 py-1 rounded-lg border border-[#0f2557] bg-white text-slate-800 focus:outline-none"
                          />
                          <button
                            type="button"
                            onClick={() => submitEditing(conv.id)}
                            className="p-1 rounded-md text-emerald-600 hover:bg-emerald-50 cursor-pointer"
                            title="Lưu tên"
                          >
                            <Check className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={cancelEditing}
                            className="p-1 rounded-md text-slate-400 hover:bg-slate-100 cursor-pointer"
                            title="Hủy"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      ) : (
                        <>
                          <button
                            type="button"
                            disabled={isStreaming}
                            onClick={() => {
                              onSelectConversation(conv.id)
                              onClose()
                            }}
                            className="flex-1 min-w-0 text-left flex items-start gap-2 cursor-pointer disabled:opacity-60"
                          >
                            <MessageSquare className="w-3.5 h-3.5 shrink-0 mt-0.5 text-[#ea580c]" />
                            <div className="min-w-0">
                              <div className="text-xs font-semibold truncate">{conv.title}</div>
                              <div className="text-[10px] text-slate-400 mt-0.5">
                                {formatVietnamTime(conv.updated_at)}
                              </div>
                            </div>
                          </button>

                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              startEditing(conv)
                            }}
                            className="p-1.5 rounded-lg text-slate-400 hover:text-[#0f2557] hover:bg-blue-100/70 opacity-75 group-hover:opacity-100 transition-colors shrink-0 cursor-pointer"
                            title="Đổi tên cuộc trò chuyện"
                          >
                            <Pencil className="w-3.5 h-3.5" />
                          </button>

                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              onDeleteConversation(conv.id)
                            }}
                            className="p-1.5 rounded-lg text-slate-400 hover:text-red-600 hover:bg-red-50 opacity-75 group-hover:opacity-100 transition-colors shrink-0 cursor-pointer"
                            title="Xóa cuộc trò chuyện"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        ) : (
          <>
            {/* Audience switcher */}
            <section>
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">
                Đối tượng tư vấn
              </div>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => onChangeAudience('sinh_vien')}
                  className={`flex flex-col items-center gap-1 p-2.5 rounded-xl border text-xs font-semibold transition-all cursor-pointer ${
                    audience === 'sinh_vien'
                      ? 'bg-blue-50 border-[#0f2557] text-[#0f2557] shadow-xs'
                      : 'bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  <GraduationCap className="w-4 h-4" />
                  <span>Sinh viên VKU</span>
                </button>

                <button
                  type="button"
                  onClick={() => onChangeAudience('hoc_sinh_12')}
                  className={`flex flex-col items-center gap-1 p-2.5 rounded-xl border text-xs font-semibold transition-all cursor-pointer ${
                    audience === 'hoc_sinh_12'
                      ? 'bg-amber-50 border-[#ea580c] text-[#9a3412] shadow-xs'
                      : 'bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  <Users className="w-4 h-4" />
                  <span>Học sinh lớp 12</span>
                </button>
              </div>
            </section>

            {/* Dynamic Scope Filters */}
            <section>
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  <Filter className="w-3.5 h-3.5 text-[#0f2557]" />
                  <span>Phạm vi tra cứu</span>
                </div>
                {hasActiveFilters && (
                  <button
                    type="button"
                    onClick={onClearFilters}
                    className="text-[11px] text-red-600 hover:underline font-medium cursor-pointer"
                  >
                    Đặt lại
                  </button>
                )}
              </div>

              <div className="space-y-2.5">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">
                    Loại tài liệu
                  </label>
                  <select
                    value={filters.doc_type}
                    onChange={(e) => onChangeFilters({ ...filters, doc_type: e.target.value })}
                    className="w-full text-xs rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-slate-800 focus:border-[#0f2557] focus:outline-none"
                  >
                    <option value="">Tất cả loại tài liệu</option>
                    {docTypes.map((dt) => (
                      <option key={dt} value={dt}>
                        {formatDocType(dt)}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Ngành học</label>
                  <select
                    value={filters.major}
                    onChange={(e) => onChangeFilters({ ...filters, major: e.target.value })}
                    className="w-full text-xs rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-slate-800 focus:border-[#0f2557] focus:outline-none"
                  >
                    <option value="">Tất cả ngành học</option>
                    {majors.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Năm / Khóa</label>
                  <select
                    value={filters.year}
                    onChange={(e) => onChangeFilters({ ...filters, year: e.target.value })}
                    className="w-full text-xs rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-slate-800 focus:border-[#0f2557] focus:outline-none"
                  >
                    <option value="">Tất cả năm / khóa</option>
                    {years.map((y) => (
                      <option key={y} value={y}>
                        {y}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </section>

            {/* Dynamic Document Catalog */}
            <section>
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  <FileText className="w-3.5 h-3.5 text-[#0f2557]" />
                  <span>Tài liệu ({filteredDocs.length})</span>
                </div>
                <button
                  type="button"
                  onClick={onReloadCatalog}
                  className="p-1 rounded-md text-slate-400 hover:text-[#0f2557] hover:bg-slate-100 transition-colors cursor-pointer"
                  title="Tải lại danh mục tài liệu"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${catalogLoading ? 'animate-spin' : ''}`} />
                </button>
              </div>

              {catalogError ? (
                <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700 leading-relaxed">
                  {catalogError}
                </div>
              ) : filteredDocs.length === 0 ? (
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-500 text-center">
                  {catalogLoading ? 'Đang tải danh mục...' : 'Không có tài liệu khớp bộ lọc.'}
                </div>
              ) : (
                <div className="space-y-2">
                  {filteredDocs.map((doc) => (
                    <div
                      key={doc.source_file}
                      className="p-2.5 rounded-xl border border-slate-200 bg-slate-50/70 hover:bg-white hover:border-[#0f2557]/30 transition-all"
                    >
                      <div className="text-xs font-semibold text-slate-800 leading-snug line-clamp-2">
                        {doc.title}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 mt-1.5 text-[10px]">
                        <span className="px-1.5 py-0.5 rounded bg-blue-100/80 text-[#0f2557] font-medium">
                          {doc.doc_type === 'ctdt'
                            ? 'CTĐT'
                            : doc.doc_type === 'quy_che'
                              ? 'Quy chế'
                              : doc.doc_type}
                        </span>
                        {doc.year && (
                          <span className="px-1.5 py-0.5 rounded bg-slate-200/80 text-slate-700">
                            {doc.year}
                          </span>
                        )}
                        {doc.major && doc.major !== 'Chung' && (
                          <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 truncate max-w-[140px]">
                            {doc.major}
                          </span>
                        )}
                      </div>
                      <div className="mt-2 flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={isStreaming}
                          onClick={() => {
                            onQuickSummary(doc)
                            onClose()
                          }}
                          className="flex-1 inline-flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-white hover:bg-[#0f2557] text-[#0f2557] hover:text-white border border-[#0f2557]/25 disabled:opacity-50 disabled:cursor-not-allowed text-[11px] font-semibold transition-colors cursor-pointer"
                        >
                          <Sparkles className="w-3 h-3" />
                          <span>Tóm tắt nhanh</span>
                        </button>
                        {doc.source_url && (
                          <a
                            href={doc.source_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg bg-slate-100 hover:bg-blue-50 text-slate-600 hover:text-[#0f2557] border border-slate-200 text-[11px] font-medium transition-colors shrink-0"
                            title="Mở văn bản gốc trên trang VKU"
                          >
                            <ExternalLink className="w-3 h-3" />
                            <span>Gốc</span>
                          </a>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </div>

      {/* Account section */}
      <div className="px-3.5 py-3 border-t border-slate-200 bg-white shrink-0">
        {isAuthenticated && user ? (
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-xs font-bold text-[#0f2557] truncate">{user.full_name}</div>
              <div className="text-[11px] text-slate-500 truncate">{user.email}</div>
            </div>
            <button
              type="button"
              onClick={onLogout}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-100 hover:bg-red-50 text-slate-700 hover:text-red-600 text-xs font-medium transition-colors shrink-0 cursor-pointer"
              title="Đăng xuất"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span>Thoát</span>
            </button>
          </div>
        ) : (
          <div className="space-y-1.5">
            <button
              type="button"
              onClick={onOpenAuth}
              className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-[#0f2557] hover:bg-[#1e3a8a] text-white text-xs font-semibold transition-colors cursor-pointer"
            >
              <LogIn className="w-3.5 h-3.5" />
              <span>Đăng nhập / Đăng ký</span>
            </button>
            <p className="text-[10px] text-slate-500 text-center">
              Đăng nhập để lưu lịch sử trò chuyện
            </p>
          </div>
        )}
      </div>

      {/* Footer health indicator */}
      <div className="px-4 py-2 border-t border-slate-200 bg-slate-50 text-[11px] text-slate-600 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-1.5">
          <span
            className={`w-2 h-2 rounded-full ${
              health?.status === 'ok' ? 'bg-emerald-500' : 'bg-red-500'
            }`}
          />
          <span className="font-medium">
            {health?.status === 'ok' ? 'API Sẵn sàng' : 'Mất kết nối API'}
          </span>
        </div>
        {health?.status === 'ok' && (
          <div className="flex items-center gap-1 text-slate-500">
            <Database className="w-3 h-3" />
            <span>
              {health.total_documents} TL • {health.total_chunks} chunks
            </span>
          </div>
        )}
      </div>
    </aside>
  )

  return (
    <>
      <div className="hidden lg:block h-full shrink-0">{sidebarContent}</div>

      {isOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div className="fixed inset-0 bg-slate-900/50" onClick={onClose} />
          <div className="relative z-10 h-full">{sidebarContent}</div>
        </div>
      )}
    </>
  )
}
