import { useEffect, useRef, useState } from 'react'
import {
  Send,
  Square,
  GraduationCap,
  Sparkles,
  BookOpenCheck,
  Filter,
  Menu,
} from 'lucide-react'
import MessageBubble from './MessageBubble.jsx'
import { formatDocType } from '../services/api.js'

const SUGGESTED_QUESTIONS = {
  sinh_vien: [
    {
      title: 'Quy chế thi & Xử lý vi phạm',
      question: 'Nếu đi thi trễ 20 phút thì có được vào phòng thi không, còn mang tài liệu bị bắt thì sao?',
    },
    {
      title: 'So sánh học phần đa ngành',
      question: 'So sánh môn Học máy (AI2013) ở ngành Trí tuệ nhân tạo với ngành Công nghệ thông tin khác nhau thế nào?',
    },
    {
      title: 'Đối chiếu chuẩn đầu ra Ngoại ngữ',
      question: 'Chuẩn đầu ra ngoại ngữ của sinh viên VKU là gì?',
    },
    {
      title: 'Điều kiện tiên quyết học phần',
      question: 'Môn CS2020 có mấy tín chỉ và cần học trước môn nào?',
    },
  ],
  hoc_sinh_12: [
    {
      title: 'Tổng quan ngành Trí tuệ nhân tạo',
      question: 'Tóm tắt chương trình đào tạo ngành Trí tuệ nhân tạo tại VKU cho học sinh lớp 12.',
    },
    {
      title: 'Tổng quan ngành Công nghệ thông tin',
      question: 'Giới thiệu chung về ngành Công nghệ thông tin (Kỹ sư) của VKU và cơ hội việc làm sau khi ra trường.',
    },
    {
      title: 'So sánh ngành AI và CNTT',
      question: 'Ngành Trí tuệ nhân tạo và ngành Công nghệ thông tin tại VKU học bao nhiêu tín chỉ và có điểm gì khác nhau?',
    },
    {
      title: 'Điều kiện tốt nghiệp & Ngoại ngữ',
      question: 'Sinh viên VKU cần đạt chuẩn ngoại ngữ và điều kiện tốt nghiệp như thế nào?',
    },
  ],
}

export default function ChatWindow({
  messages,
  audience,
  filters,
  isStreaming,
  onSendMessage,
  onStopStreaming,
  onOpenSidebar,
  onClearFilters,
}) {
  const [input, setInput] = useState('')
  const bottomRef = useRef(null)
  const textareaRef = useRef(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const activeFilterTags = [
    filters.doc_type ? `Loại: ${formatDocType(filters.doc_type)}` : null,
    filters.major ? `Ngành: ${filters.major}` : null,
    filters.year ? `Năm/Khóa: ${filters.year}` : null,
  ].filter(Boolean)

  const handleSubmit = (e) => {
    e?.preventDefault()
    const trimmed = input.trim()
    if (!trimmed || isStreaming) return
    onSendMessage(trimmed)
    setInput('')
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto'
    }
  }

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSubmit()
    }
  }

  const handleInputChange = (e) => {
    setInput(e.target.value)
    const el = e.target
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 150)}px`
  }

  const suggestions = SUGGESTED_QUESTIONS[audience] || SUGGESTED_QUESTIONS.sinh_vien

  return (
    <main className="flex-1 flex flex-col min-w-0 h-full bg-slate-50">
      {/* Top header */}
      <header className="h-14 px-4 sm:px-6 bg-white border-b border-slate-200 flex items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={onOpenSidebar}
            className="lg:hidden p-2 -ml-2 rounded-lg text-slate-600 hover:bg-slate-100 cursor-pointer"
            aria-label="Mở thanh bên"
          >
            <Menu className="w-5 h-5" />
          </button>
          <div className="min-w-0">
            <h1 className="text-sm sm:text-base font-bold text-[#0f2557] truncate">
              Trợ lý Học vụ &amp; Tuyển sinh VKU
            </h1>
            <p className="text-[11px] text-slate-500 truncate hidden sm:block">
              Tra cứu Chương trình đào tạo, Quy chế thi &amp; Chuẩn đầu ra có trích dẫn nguồn gốc
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span
            className={`inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-full border ${
              audience === 'hoc_sinh_12'
                ? 'bg-amber-50 text-amber-800 border-amber-200'
                : 'bg-blue-50 text-[#0f2557] border-blue-200'
            }`}
          >
            <GraduationCap className="w-3.5 h-3.5" />
            {audience === 'hoc_sinh_12' ? 'Chế độ: Học sinh lớp 12' : 'Chế độ: Sinh viên VKU'}
          </span>
        </div>
      </header>

      {/* Active filter banner */}
      {activeFilterTags.length > 0 && (
        <div className="px-4 sm:px-6 py-2 bg-blue-50/70 border-b border-blue-100 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5 text-[#0f2557]">
            <Filter className="w-3.5 h-3.5 text-[#ea580c]" />
            <span className="font-medium">Đang lọc phạm vi:</span>
            {activeFilterTags.map((tag) => (
              <span
                key={tag}
                className="px-2 py-0.5 rounded-md bg-white border border-blue-200 text-slate-700 font-medium"
              >
                {tag}
              </span>
            ))}
          </div>
          <button
            type="button"
            onClick={onClearFilters}
            className="text-red-600 hover:text-red-700 font-medium hover:underline cursor-pointer"
          >
            Xóa bộ lọc
          </button>
        </div>
      )}

      {/* Messages area */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-6">
        <div className="max-w-4xl mx-auto">
          {messages.length === 0 ? (
            <div className="py-6 sm:py-10 flex flex-col items-center text-center">
              <div className="w-14 h-14 rounded-2xl bg-gradient-to-br from-[#0f2557] via-[#1e3a8a] to-[#ea580c] text-white flex items-center justify-center shadow-md mb-4">
                <BookOpenCheck className="w-7 h-7" />
              </div>
              <h2 className="text-xl sm:text-2xl font-bold text-[#0f2557]">
                Xin chào! Tôi có thể giúp gì cho bạn?
              </h2>
              <p className="text-sm text-slate-600 max-w-xl mt-2 leading-relaxed">
                {audience === 'hoc_sinh_12'
                  ? 'Bạn đang ở chế độ tư vấn Học sinh lớp 12. Hãy hỏi về ngành học, chương trình đào tạo, cơ hội việc làm hoặc điều kiện tốt nghiệp tại VKU.'
                  : 'Bạn đang ở chế độ Sinh viên VKU. Hãy tra cứu mã học phần, điều kiện học trước, quy chế thi kết thúc học phần hoặc đối chiếu chuẩn đầu ra.'}
              </p>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 w-full mt-7 text-left">
                {suggestions.map((item) => (
                  <button
                    key={item.title}
                    type="button"
                    onClick={() => onSendMessage(item.question)}
                    className="group p-4 rounded-xl bg-white border border-slate-200 hover:border-[#0f2557]/50 hover:shadow-md transition-all cursor-pointer"
                  >
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-[#ea580c] mb-1">
                      <Sparkles className="w-3.5 h-3.5" />
                      <span>{item.title}</span>
                    </div>
                    <p className="text-sm text-slate-700 group-hover:text-[#0f2557] leading-snug">
                      {item.question}
                    </p>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="space-y-6">
              {messages.map((msg) => (
                <MessageBubble key={msg.id} message={msg} />
              ))}
              <div ref={bottomRef} />
            </div>
          )}
        </div>
      </div>

      {/* Input footer */}
      <div className="px-4 sm:px-6 py-3.5 bg-white border-t border-slate-200 shrink-0">
        <form onSubmit={handleSubmit} className="max-w-4xl mx-auto">
          <div className="flex items-end gap-2 bg-slate-50 border border-slate-300 focus-within:border-[#0f2557] focus-within:ring-2 focus-within:ring-[#0f2557]/15 rounded-2xl px-3.5 py-2 transition-all">
            <textarea
              ref={textareaRef}
              rows={1}
              value={input}
              onChange={handleInputChange}
              onKeyDown={handleKeyDown}
              placeholder={
                audience === 'hoc_sinh_12'
                  ? 'Hỏi về ngành học, chương trình đào tạo, cơ hội việc làm tại VKU...'
                  : 'Nhập câu hỏi về mã học phần, quy chế thi, chuẩn đầu ra...'
              }
              className="flex-1 bg-transparent resize-none outline-none text-sm text-slate-800 placeholder:text-slate-400 py-1.5 max-h-36"
              disabled={isStreaming}
            />

            {isStreaming ? (
              <button
                type="button"
                onClick={onStopStreaming}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-700 text-white text-xs font-semibold transition-colors shrink-0 cursor-pointer"
                title="Dừng sinh câu trả lời"
              >
                <Square className="w-3.5 h-3.5 fill-current" />
                <span>Dừng</span>
              </button>
            ) : (
              <button
                type="submit"
                disabled={!input.trim()}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#0f2557] hover:bg-[#1e3a8a] disabled:bg-slate-300 disabled:cursor-not-allowed text-white text-xs font-semibold transition-colors shrink-0 cursor-pointer"
                title="Gửi câu hỏi"
              >
                <Send className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">Gửi</span>
              </button>
            )}
          </div>
          <p className="text-[11px] text-slate-400 text-center mt-2">
            Câu trả lời được tổng hợp từ tài liệu chính thức của VKU. Nhấn vào thẻ nguồn bên dưới mỗi câu trả lời để đối chiếu nguyên văn.
          </p>
        </form>
      </div>
    </main>
  )
}
