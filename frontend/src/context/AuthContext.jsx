import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import {
  clearStoredToken,
  fetchCurrentUser,
  getStoredToken,
  loginUser,
  registerUser,
  setStoredToken,
} from '../services/api.js'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => getStoredToken())
  const [user, setUser] = useState(null)
  const [authLoading, setAuthLoading] = useState(() => Boolean(getStoredToken()))

  const logout = useCallback(() => {
    clearStoredToken()
    setToken('')
    setUser(null)
  }, [])

  useEffect(() => {
    let active = true
    const stored = getStoredToken()
    if (!stored) {
      setAuthLoading(false)
      return undefined
    }

    fetchCurrentUser(stored)
      .then((profile) => {
        if (active) {
          setUser(profile)
          setToken(stored)
        }
      })
      .catch(() => {
        if (active) {
          clearStoredToken()
          setToken('')
          setUser(null)
        }
      })
      .finally(() => {
        if (active) setAuthLoading(false)
      })

    return () => {
      active = false
    }
  }, [])

  const login = useCallback(async ({ email, password }) => {
    const data = await loginUser({ email, password })
    setStoredToken(data.access_token)
    setToken(data.access_token)
    setUser(data.user)
    return data.user
  }, [])

  const register = useCallback(async ({ email, password, full_name, default_audience }) => {
    const data = await registerUser({ email, password, full_name, default_audience })
    setStoredToken(data.access_token)
    setToken(data.access_token)
    setUser(data.user)
    return data.user
  }, [])

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        isAuthenticated: Boolean(user && token),
        authLoading,
        login,
        register,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider')
  }
  return ctx
}
