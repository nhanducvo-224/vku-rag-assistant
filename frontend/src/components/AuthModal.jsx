import { useState } from 'react'
import { X, LogIn, UserPlus, GraduationCap, Users, AlertCircle } from 'lucide-react'
import { useAuth } from '../context/AuthContext.jsx'

export default function AuthModal({ isOpen, onClose, onSuccess }) {
  const { login, register } = useAuth()
  const [tab, setTab] = useState('login') // 'login' | 'register'
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [defaultAudience, setDefaultAudience] = useState('sinh_vien')
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)

  if (!isOpen) return null

  const resetErrorAndSwitch = (nextTab) => {
    setTab(nextTab)
    setError('')
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setSubmitting(true)
    try {
      let profile
      if (tab === 'login') {
        profile = await login({ email: email.trim(), password })
      } else {
        if (password.length < 6) {
          setError('Mật khẩu cần có ít nhất 6 ký tự.')
          setSubmitting(false)
          return
        }
        profile = await register({
          email: email.trim(),
          password,
          full_name: fullName.trim(),
          default_audience: defaultAudience,
        })
      }
      onSuccess?.(profile)
      onClose()
      setPassword('')
    } catch (err) {
      setError(err.message || 'Đã xảy ra lỗi. Vui lòng thử lại.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-[1px] p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md bg-white rounded-2xl shadow-2xl border border-slate-200 overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-5 py-4 bg-[#0f2557] text-white flex items-center justify-between">
          <div>
            <h2 className="text-base font-bold">
              {tab === 'login' ? 'Đăng nhập tài khoản VKU' : 'Tạo tài khoản mới'}
            </h2>
            <p className="text-xs text-blue-200 mt-0.5">
              Lưu lịch sử hỏi đáp &amp; đồng bộ trên mọi phiên tra cứu
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-blue-100 hover:text-white hover:bg-white/10 cursor-pointer"
            aria-label="Đóng"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Tab switcher */}
        <div className="grid grid-cols-2 border-b border-slate-200 bg-slate-50">
          <button
            type="button"
            onClick={() => resetErrorAndSwitch('login')}
            className={`py-2.5 text-xs font-semibold inline-flex items-center justify-center gap-1.5 border-b-2 transition-colors cursor-pointer ${
              tab === 'login'
                ? 'border-[#0f2557] text-[#0f2557] bg-white'
                : 'border-transparent text-slate-500 hover:text-slate-700'
            }`}
          >
            <LogIn className="w-3.5 h-3.5" />
            <span>Đăng nhập</span>
          </button>
          <button
            type="button"
            onClick={() => resetErrorAndSwitch('register')}
            className={`py-2.5 text-xs font-semibold inline-flex items-center justify-center gap-1.5 border-b-2 transition-colors cursor-pointer ${
              tab === 'register'
                ? 'border-[#0f2557] text-[#0f2557] bg-white'
                : 'border-transparent text-slate-500 hover:text-slate-700'
            }`}
          >
            <UserPlus className="w-3.5 h-3.5" />
            <span>Đăng ký</span>
          </button>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="p-5 space-y-3.5">
          {error && (
            <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {tab === 'register' && (
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Họ và tên</label>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Nguyễn Văn A"
                className="w-full text-sm rounded-xl border border-slate-300 px-3 py-2 focus:border-[#0f2557] focus:ring-2 focus:ring-[#0f2557]/15 focus:outline-none"
              />
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Email</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="sinhvien@vku.udn.vn"
              className="w-full text-sm rounded-xl border border-slate-300 px-3 py-2 focus:border-[#0f2557] focus:ring-2 focus:ring-[#0f2557]/15 focus:outline-none"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Mật khẩu</label>
            <input
              type="password"
              required
              minLength={tab === 'register' ? 6 : 1}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={tab === 'register' ? 'Tối thiểu 6 ký tự' : 'Nhập mật khẩu'}
              className="w-full text-sm rounded-xl border border-slate-300 px-3 py-2 focus:border-[#0f2557] focus:ring-2 focus:ring-[#0f2557]/15 focus:outline-none"
            />
          </div>

          {tab === 'register' && (
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1.5">
                Vai trò mặc định
              </label>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setDefaultAudience('sinh_vien')}
                  className={`flex items-center justify-center gap-1.5 py-2 px-3 rounded-xl border text-xs font-semibold transition-colors cursor-pointer ${
                    defaultAudience === 'sinh_vien'
                      ? 'bg-blue-50 border-[#0f2557] text-[#0f2557]'
                      : 'bg-slate-50 border-slate-200 text-slate-600'
                  }`}
                >
                  <GraduationCap className="w-4 h-4" />
                  <span>Sinh viên VKU</span>
                </button>
                <button
                  type="button"
                  onClick={() => setDefaultAudience('hoc_sinh_12')}
                  className={`flex items-center justify-center gap-1.5 py-2 px-3 rounded-xl border text-xs font-semibold transition-colors cursor-pointer ${
                    defaultAudience === 'hoc_sinh_12'
                      ? 'bg-amber-50 border-[#ea580c] text-[#9a3412]'
                      : 'bg-slate-50 border-slate-200 text-slate-600'
                  }`}
                >
                  <Users className="w-4 h-4" />
                  <span>Học sinh lớp 12</span>
                </button>
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full py-2.5 rounded-xl bg-[#0f2557] hover:bg-[#1e3a8a] disabled:opacity-60 text-white text-sm font-semibold transition-colors cursor-pointer"
          >
            {submitting
              ? 'Đang xử lý...'
              : tab === 'login'
                ? 'Đăng nhập'
                : 'Tạo tài khoản'}
          </button>

          <button
            type="button"
            onClick={onClose}
            className="w-full py-2 rounded-xl text-xs text-slate-500 hover:text-slate-700 hover:bg-slate-100 transition-colors cursor-pointer"
          >
            Tiếp tục dùng ở chế độ khách (không lưu lịch sử)
          </button>
        </form>
      </div>
    </div>
  )
}
