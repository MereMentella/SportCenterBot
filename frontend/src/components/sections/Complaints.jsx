import { useEffect, useState } from 'react'
import { getComplaints, updateComplaint } from '../../api'
import { useRole } from '../../RoleContext'

const TOPIC_COLOR = { 'בריכה': '#21C2F8', 'חד"כ': '#F2994A', 'אחר': '#8FB7D6' }

function TriageActions({ complaint, onAction }) {
  const [busy, setBusy] = useState(false)

  async function run(action) {
    setBusy(true)
    try {
      await onAction(complaint, action)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex gap-1.5">
      <button
        disabled={busy}
        onClick={() => run('assign')}
        title="העבר לטיפול הקבלה"
        className="rounded-lg border border-[#DFEBFA] bg-[#F5FAFE] px-2.5 py-1 text-[11px] font-bold text-[#3E87B7] hover:bg-[#DFEBFA] disabled:opacity-40"
      >
        העבר לקבלה
      </button>
      <button
        disabled={busy}
        onClick={() => run('handled')}
        title="סמן כטופל"
        className="rounded-lg bg-[#27AE60] px-2.5 py-1 text-[11px] font-bold text-white hover:bg-[#219653] disabled:opacity-40"
      >
        טופל
      </button>
      <button
        disabled={busy}
        onClick={() => run('dismiss')}
        title="לא פנייה אמיתית"
        className="rounded-lg border border-[#F5D6CC] bg-white px-2.5 py-1 text-[11px] font-bold text-[#C6431E] hover:bg-[#FDEDE9] disabled:opacity-40"
      >
        דחה
      </button>
    </div>
  )
}

export default function Complaints() {
  const { role } = useRole()
  const [complaints, setComplaints] = useState(null)
  const [error, setError] = useState(null)
  const [openOnly, setOpenOnly] = useState(true)

  function refresh() {
    getComplaints()
      .then(setComplaints)
      .catch((e) => setError(e.message))
  }

  useEffect(refresh, [])

  async function handleAction(complaint, action) {
    try {
      await updateComplaint(complaint.row, { action })
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  const visible = complaints?.filter((c) => (openOnly ? !c.resolution : true))
  const openCount = complaints?.filter((c) => !c.resolution).length

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">פניות ציבור</h1>
        {complaints && (
          <label className="flex items-center gap-2 text-[13px] font-semibold text-[#3E87B7]">
            <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
            רק פניות פתוחות ({openCount})
          </label>
        )}
      </div>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">
        פניות שנרשמו על ידי הבוט מפניות חברים, ישירות מגיליון פניות ציבור החי.
        {role !== 'manager' && ' טיפול בפניות פתוחות מוגבל לתפקיד מנהל.'}
      </p>

      {error && <div className="mb-3 text-[13.5px] text-[#C6431E]">{error}</div>}
      {!complaints && !error && <div className="text-[13.5px] text-[#5b7b8f]">טוען פניות...</div>}

      {complaints && (
        <div className="overflow-hidden rounded-2xl border border-[#DFEBFA] bg-white">
          <div
            className="grid items-center gap-2 bg-[#F5FAFE] px-4.5 py-3 text-[11.5px] font-bold text-[#3E87B7]"
            style={{ gridTemplateColumns: '110px 110px 80px 1fr 130px 220px' }}
          >
            <div>שם</div>
            <div>טלפון</div>
            <div>תחום</div>
            <div>פרטים</div>
            <div>סטטוס</div>
            <div>פעולות</div>
          </div>
          {visible.map((c) => (
            <div
              key={c.row}
              className="grid items-center gap-2 border-t border-[#F0F6FB] px-4.5 py-3.5 text-[13px] hover:bg-[#FBFDFF]"
              style={{ gridTemplateColumns: '110px 110px 80px 1fr 130px 220px' }}
            >
              <div className="font-semibold">{c.customer_name || '—'}</div>
              <div className="text-[#5b7b8f]">{c.customer_phone || '—'}</div>
              <div className="flex items-center gap-1.5">
                <span className="h-1.75 w-1.75 rounded-full" style={{ background: TOPIC_COLOR[c.topic] || '#8FB7D6' }} />
                {c.topic || 'אחר'}
              </div>
              <div className="truncate text-[#5b7b8f]" title={c.details}>{c.details}</div>
              <div>
                {c.resolution ? (
                  <span className="rounded-full bg-[#E7F9EE] px-2.5 py-0.5 text-[11.5px] font-bold text-[#1B7A43]">
                    טופל ({c.resolved_date})
                  </span>
                ) : (
                  <span className="rounded-full bg-[#FDEDE9] px-2.5 py-0.5 text-[11.5px] font-bold text-[#C6431E]">
                    פתוח
                  </span>
                )}
              </div>
              <div>
                {c.resolution ? (
                  <span className="text-[12px] text-[#5b7b8f]">{c.resolution}</span>
                ) : role === 'manager' ? (
                  <TriageActions complaint={c} onAction={handleAction} />
                ) : (
                  <span className="text-[12px] text-[#5b7b8f]">ממתין לטיפול מנהל</span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
