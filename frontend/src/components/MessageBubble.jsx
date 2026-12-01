import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Bot, Sparkles, User, AlertCircle, BookMarked, MessageSquareText } from 'lucide-react'
import CitationPanel from './CitationPanel.jsx'

function replaceSimpleLatex(text) {
  let out = text
  // Thay thế các biểu thức $...$ đơn giản (vd: $\ge 2.00$, $\le 15$, $3 \times 2$)
  out = out.replace(/\$([^$\n]{1,60})\$/g, (_, inner) => {
    return inner
      .replace(/\\geq?/g, '≥')
      .replace(/\\leq?/g, '≤')
      .replace(/\\times/g, '×')
      .replace(/\\approx/g, '≈')
      .replace(/\\pm/g, '±')
      .replace(/\\(?:to|rightarrow)/g, '→')
      .replace(/\\neq/g, '≠')
      .replace(/\\cdot/g, '·')
      .replace(/\s+/g, ' ')
      .trim()
  })
  // Thay thế các lệnh LaTeX rời nếu không bọc dấu $
  out = out
    .replace(/\\geq?/g, '≥')
    .replace(/\\leq?/g, '≤')
    .replace(/\\times/g, '×')
    .replace(/\\approx/g, '≈')
    .replace(/\\pm/g, '±')
    .replace(/\\(?:to|rightarrow)/g, '→')
    .replace(/\\neq/g, '≠')
  return out
}

function sanitizeMarkdown(rawText) {
  if (!rawText) return ''
  let text = replaceSimpleLatex(rawText)

  // Gỡ backtick bọc trích dẫn nguồn (vd: `[Tên tài liệu — Mục]` -> [Tên tài liệu — Mục])
  text = text.replace(/`(\[[^`\n]+\])`/g, '$1')

  // Xử lý từng dòng để bảo vệ bảng Markdown khỏi thẻ <br> và dấu | trong ngoặc vuông [...]
  const lines = text.split('\n')
  const sanitizedLines = lines.map((line) => {
    const trimmed = line.trim()
    const isTableLine = trimmed.startsWith('|') && trimmed.endsWith('|')
    if (isTableLine) {
      let safeLine = line.replace(/<br\s*\/?>/gi, '; ')
      // Nếu lỡ có dấu | nằm trong cặp ngoặc vuông [...] trên dòng bảng -> đổi thành ' — '
      safeLine = safeLine.replace(/\[([^\]]+)\]/g, (match, inner) => {
        if (!inner.includes('|')) return match
        return `[${inner.replace(/\s*\|\s*/g, ' — ')}]`
      })
      return safeLine
    }
    return line.replace(/<br\s*\/?>/gi, '\n')
  })

  return sanitizedLines.join('\n')
}

export default function MessageBubble({ message }) {
  const isUser = message.role === 'user'

  if (isUser) {
    return (
      <div className="flex justify-end gap-3">
        <div className="max-w-[85%] sm:max-w-[75%] rounded-2xl rounded-tr-sm bg-[#0f2557] text-white px-4 py-3 shadow-xs">
          <p className="text-sm leading-relaxed whitespace-pre-wrap">{message.content}</p>
        </div>
        <div className="w-8 h-8 rounded-full bg-slate-200 text-slate-700 flex items-center justify-center shrink-0 mt-0.5">
          <User className="w-4 h-4" />
        </div>
      </div>
    )
  }

  const isSummary = message.mode === 'summary'

  return (
    <div className="flex items-start gap-3">
      <div className="w-8 h-8 rounded-full bg-gradient-to-br from-[#0f2557] to-[#1e40af] text-white flex items-center justify-center shrink-0 mt-0.5 shadow-xs">
        <Bot className="w-4 h-4" />
      </div>

      <div className="flex-1 min-w-0 max-w-[92%] sm:max-w-[86%]">
        {/* Badges row */}
        <div className="flex flex-wrap items-center gap-1.5 mb-1.5">
          <span className="text-xs font-semibold text-[#0f2557]">VKU Assistant</span>

          {message.mode && (
            <span
              className={`inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full ${
                isSummary
                  ? 'bg-amber-100 text-amber-800 border border-amber-200'
                  : 'bg-blue-50 text-blue-700 border border-blue-200'
              }`}
            >
              {isSummary ? (
                <BookMarked className="w-3 h-3" />
              ) : (
                <MessageSquareText className="w-3 h-3" />
              )}
              {isSummary ? 'Tóm tắt' : 'Hỏi đáp'}
            </span>
          )}

          {message.modelUsed && (
            <span className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 border border-slate-200">
              <Sparkles className="w-3 h-3 text-[#ea580c]" />
              {message.modelUsed}
            </span>
          )}
        </div>

        {/* Message card */}
        <div
          className={`rounded-2xl rounded-tl-sm px-4 py-3.5 shadow-xs border ${
            message.isError
              ? 'bg-red-50 border-red-200 text-red-800'
              : 'bg-white border-slate-200/90 text-slate-800'
          }`}
        >
          {message.isError ? (
            <div className="flex items-start gap-2.5 text-sm">
              <AlertCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
              <p className="leading-relaxed">{message.content}</p>
            </div>
          ) : (
            <>
              {message.content ? (
                <div className="vku-markdown text-sm">
                  <ReactMarkdown
                    remarkPlugins={[remarkGfm]}
                    components={{
                      table: ({ node, ...props }) => (
                        <div className="overflow-x-auto my-2">
                          <table {...props} />
                        </div>
                      ),
                    }}
                  >
                    {sanitizeMarkdown(message.content)}
                  </ReactMarkdown>
                  {message.isStreaming && (
                    <span className="inline-block w-2 h-4 ml-1 align-middle bg-[#ea580c] animate-pulse rounded-xs" />
                  )}
                </div>
              ) : (
                <div className="flex items-center gap-2 text-sm text-slate-500 py-1">
                  <span className="w-2 h-2 rounded-full bg-[#0f2557] animate-bounce [animation-delay:-0.2s]" />
                  <span className="w-2 h-2 rounded-full bg-[#ea580c] animate-bounce [animation-delay:-0.1s]" />
                  <span className="w-2 h-2 rounded-full bg-red-600 animate-bounce" />
                  <span className="ml-1 text-xs">Đang tra cứu tài liệu VKU...</span>
                </div>
              )}

              {!message.isStreaming && <CitationPanel citations={message.citations} />}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
