import { useEffect, useRef, useState } from 'react'
import { Pencil, RotateCcw, Send, Trash2 } from 'lucide-react'
import logo from './assets/sportcenter-logo.svg'

const STORAGE_SESSION_KEY = 'sportcenter_session_id'

function CategoryBadge({ category }) {
  return (
    <span className="rounded-full border border-[var(--border)] px-2 py-0.5 text-xs text-[var(--ink)]/60">
      {category}
    </span>
  )
}

function Message({ msg, onEdit, onDelete }) {
  const isUser = msg.role === 'user'
  return (
    <div className={`group flex ${isUser ? 'justify-start' : 'justify-end'}`}>
      <div className="flex max-w-[80%] items-start gap-1">
        {isUser && (
          <div className="mt-1 flex shrink-0 gap-1 opacity-0 transition-opacity group-hover:opacity-100">
            <button
              onClick={() => onEdit(msg.id)}
              title="עריכה ושליחה מחדש"
              className="rounded p-1 text-[var(--ink)]/40 hover:bg-[var(--surface)] hover:text-[var(--ink)]"
            >
              <Pencil size={14} />
            </button>
            <button
              onClick={() => onDelete(msg.id)}
              title="מחיקה"
              className="rounded p-1 text-[var(--ink)]/40 hover:bg-[var(--surface)] hover:text-red-500"
            >
              <Trash2 size={14} />
            </button>
          </div>
        )}

        <div
          dir="rtl"
          className={`rounded-2xl px-4 py-2 whitespace-pre-wrap ${
            isUser
              ? 'bg-[var(--bubble-user)] text-white'
              : 'bg-[var(--bubble-bot)] text-[var(--ink)]'
          }`}
        >
          <div>{msg.text}</div>

          {!isUser && msg.resolved === false && (
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
              {msg.isComplaint ? (
                <span className="rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200 px-2 py-0.5 font-medium">
                  {msg.loggedToSheets ? '✓ נרשם כתלונה' : '⚠ נשמר מקומית (לא סונכרן ל-Sheets)'}
                </span>
              ) : (
                <span className="rounded-full bg-black/5 dark:bg-white/10 px-2 py-0.5">
                  לא נמצא במאגר הידע
                </span>
              )}
              <CategoryBadge category={msg.category} />
            </div>
          )}
        </div>

        {!isUser && (
          <div className="mt-1 flex shrink-0 gap-1 opacity-0 transition-opacity group-hover:opacity-100">
            <button
              onClick={() => onDelete(msg.id)}
              title="מחיקה"
              className="rounded p-1 text-[var(--ink)]/40 hover:bg-[var(--surface)] hover:text-red-500"
            >
              <Trash2 size={14} />
            </button>
          </div>
        )}
      </div>
    </div>
  )
}

export default function App() {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [sessionId, setSessionId] = useState(
    () => localStorage.getItem(STORAGE_SESSION_KEY) || null,
  )
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const bottomRef = useRef(null)
  const nextId = useRef(0)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, loading])

  useEffect(() => {
    if (sessionId) localStorage.setItem(STORAGE_SESSION_KEY, sessionId)
  }, [sessionId])

  async function sendMessage(e) {
    e.preventDefault()
    const text = input.trim()
    if (!text || loading) return

    setInput('')
    setError(null)
    setMessages((prev) => [...prev, { id: nextId.current++, role: 'user', text }])
    setLoading(true)

    try {
      const res = await fetch('/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, session_id: sessionId }),
      })

      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `הבקשה נכשלה (${res.status})`)
      }

      const data = await res.json()
      setSessionId(data.session_id)
      setMessages((prev) => [
        ...prev,
        {
          id: nextId.current++,
          role: 'bot',
          text: data.reply,
          resolved: data.resolved,
          isComplaint: data.is_complaint,
          category: data.category,
          loggedToSheets: data.logged_to_sheets,
        },
      ])
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  async function resetConversation() {
    setError(null)
    try {
      const res = await fetch('/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId }),
      })
      const data = await res.json()
      setSessionId(data.session_id)
      setMessages([])
    } catch (err) {
      setError(err.message)
    }
  }

  function deleteMessage(id) {
    setError(null)
    setMessages((prev) => prev.filter((m) => m.id !== id))
  }

  function editMessage(id) {
    const index = messages.findIndex((m) => m.id === id)
    if (index === -1) return
    setError(null)
    setInput(messages[index].text)
    setMessages((prev) => prev.slice(0, index))
  }

  return (
    <div
      dir="rtl"
      className="mx-auto flex h-svh max-w-2xl flex-col bg-[var(--bg)]"
    >
      <header className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
        <div className="flex items-center gap-3">
          <img src={logo} alt="מרכז הספורט מודיעין" className="h-10 w-auto" />
          <div>
            <h1 className="text-lg font-semibold text-[var(--ink)]">עוזר קבלה</h1>
            <p className="text-xs text-[var(--ink)]/50">כלי פנימי — לשימוש צוות הקבלה בלבד</p>
          </div>
        </div>
        <button
          onClick={resetConversation}
          className="flex items-center gap-1.5 rounded-md border border-[var(--border)] px-3 py-1.5 text-sm text-[var(--ink)]/70 hover:bg-[var(--surface)]"
        >
          <RotateCcw size={14} />
          איפוס שיחה
        </button>
      </header>

      <main className="flex-1 space-y-3 overflow-y-auto p-4">
        {messages.length === 0 && (
          <p className="mt-8 text-center text-sm text-[var(--ink)]/40">
            הקלידו שאלה או תיאור מקרה כדי להתחיל
          </p>
        )}
        {messages.map((msg) => (
          <Message key={msg.id} msg={msg} onEdit={editMessage} onDelete={deleteMessage} />
        ))}
        {loading && (
          <div className="flex justify-end">
            <div className="rounded-2xl bg-[var(--bubble-bot)] px-4 py-2 text-sm text-[var(--ink)]/50">
              רק רגע…
            </div>
          </div>
        )}
        {error && (
          <div className="rounded-md bg-red-50 dark:bg-red-950 px-4 py-2 text-sm text-red-700 dark:text-red-300">
            {error}
          </div>
        )}
        <div ref={bottomRef} />
      </main>

      <form onSubmit={sendMessage} className="flex gap-2 border-t border-[var(--border)] p-3">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="במה הלקוח/ה צריכ/ה עזרה?"
          dir="auto"
          className="flex-1 rounded-md border border-[var(--border)] bg-transparent px-3 py-2 text-sm text-[var(--ink)] focus:outline-none focus:ring-1 focus:ring-[var(--brand)]"
        />
        <button
          type="submit"
          disabled={loading || !input.trim()}
          className="flex items-center gap-1.5 rounded-md bg-[var(--brand)] px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
        >
          <Send size={14} />
          שליחה
        </button>
      </form>
    </div>
  )
}
