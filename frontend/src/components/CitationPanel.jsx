import { useState } from 'react'
import { BookOpen, ExternalLink, FileText, X } from 'lucide-react'

export default function CitationPanel({ citations = [] }) {
  const [activeCitation, setActiveCitation] = useState(null)

  if (!citations || citations.length === 0) return null

  return (
    <div className="mt-3 pt-3 border-t border-slate-200/80">
      <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">
        <BookOpen className="w-3.5 h-3.5 text-[#0f2557]" />
        <span>Nguồn tham khảo ({citations.length})</span>
      </div>

      <div className="flex flex-wrap gap-2">
        {citations.map((cit, idx) => {
          const subtitleParts = [cit.section, cit.page].filter(Boolean)
          return (
            <button
              key={`${cit.source_file}-${cit.section}-${idx}`}
              type="button"
              onClick={() => setActiveCitation(cit)}
              className="group text-left inline-flex items-start gap-2 px-3 py-1.5 rounded-lg border border-slate-200 bg-slate-50 hover:bg-blue-50/70 hover:border-[#0f2557]/40 transition-colors max-w-full cursor-pointer"
              title="Bấm để xem nguyên văn đoạn trích từ tài liệu gốc"
            >
              <FileText className="w-3.5 h-3.5 text-[#ea580c] shrink-0 mt-0.5" />
              <span className="text-xs leading-snug text-slate-700 group-hover:text-[#0f2557] break-words">
                <span className="font-medium">{cit.title}</span>
                {subtitleParts.length > 0 && (
                  <span className="text-slate-500"> | {subtitleParts.join(' | ')}</span>
                )}
              </span>
            </button>
          )
        })}
      </div>

      {activeCitation && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-[1px] p-4"
          onClick={() => setActiveCitation(null)}
        >
          <div
            className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-2xl max-h-[82vh] flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal header */}
            <div className="px-5 py-4 bg-[#0f2557] text-white flex items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2 text-xs text-amber-300 font-medium mb-1">
                  <FileText className="w-3.5 h-3.5" />
                  <span>Trích đoạn tài liệu gốc</span>
                  {activeCitation.year && <span>• {activeCitation.year}</span>}
                  {activeCitation.doc_number && <span>• {activeCitation.doc_number}</span>}
                </div>
                <h3 className="text-sm sm:text-base font-semibold leading-snug">
                  {activeCitation.title}
                </h3>
                {(activeCitation.section || activeCitation.page) && (
                  <p className="text-xs text-blue-100 mt-1">
                    {[activeCitation.section, activeCitation.page].filter(Boolean).join(' | ')}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setActiveCitation(null)}
                className="p-1.5 rounded-lg text-blue-100 hover:text-white hover:bg-white/10 transition-colors shrink-0 cursor-pointer"
                aria-label="Đóng"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Modal body */}
            <div className="p-5 overflow-y-auto flex-1 bg-slate-50">
              {activeCitation.snippet ? (
                <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-slate-800 bg-white border border-slate-200 rounded-xl p-4 shadow-xs">
                  {activeCitation.snippet}
                </pre>
              ) : (
                <p className="text-sm text-slate-500 italic">
                  Không có đoạn trích chi tiết cho nguồn này.
                </p>
              )}
            </div>

            {/* Modal footer */}
            <div className="px-5 py-3 bg-white border-t border-slate-200 flex items-center justify-between gap-3 text-xs text-slate-500">
              <span className="truncate">Tệp nguồn: {activeCitation.source_file}</span>
              <div className="flex items-center gap-2 shrink-0">
                {activeCitation.source_url && (
                  <a
                    href={activeCitation.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-blue-50 hover:bg-[#0f2557] text-[#0f2557] hover:text-white border border-blue-200 font-semibold transition-colors"
                  >
                    <span>Mở văn bản gốc</span>
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
                <button
                  type="button"
                  onClick={() => setActiveCitation(null)}
                  className="px-3.5 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium transition-colors cursor-pointer"
                >
                  Đóng
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
