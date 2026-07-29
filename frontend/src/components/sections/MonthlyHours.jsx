import { useEffect, useRef, useState } from 'react'
import { getSchedule, publishSchedule, saveSchedule } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER } from '../SuggestionControls'

const HEBREW_WEEKDAYS = { 0: 'ראשון', 1: 'שני', 2: 'שלישי', 3: 'רביעי', 4: 'חמישי', 5: 'שישי', 6: 'שבת' }

function ScheduleSuggestion({ proposal, pending, spanClass = 'col-span-4' }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div ref={ref} className={`${spanClass} rounded-lg border px-3 py-2.5`} style={{ background: SUGGESTION_BG, borderColor: SUGGESTION_BORDER }}>
      <div className="text-[12.5px]"><SuggestionDiff before={proposal.before} after={proposal.after} /></div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function daysInRange(startIso, endIso) {
  const start = new Date(startIso)
  const end = new Date(endIso)
  const days = []
  for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) {
    days.push(new Date(d))
  }
  return days
}

function isoDate(d) {
  return d.toISOString().slice(0, 10)
}

function DayEditor({ date, weekdayDefault, exception, onSave, onClose }) {
  const [pool, setPool] = useState(exception?.pool ?? weekdayDefault.pool ?? '')
  const [gym, setGym] = useState(exception?.gym ?? weekdayDefault.gym ?? '')
  const [note, setNote] = useState(exception?.note ?? '')
  const [closed, setClosed] = useState(exception?.closed ?? false)

  return (
    <div className="col-span-4 rounded-xl border border-[#21C2F8] bg-[#F5FAFE] p-3.5">
      <div className="mb-2 flex items-center gap-2">
        <input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
        <span className="text-[12.5px] font-bold">סגור ביום זה</span>
      </div>
      {!closed && (
        <div className="mb-2 flex gap-2">
          <input
            className="w-32 rounded-lg border border-[#DFEBFA] px-2 py-1 text-[12.5px]"
            placeholder="שעות בריכה"
            value={pool}
            onChange={(e) => setPool(e.target.value)}
          />
          <input
            className="w-32 rounded-lg border border-[#DFEBFA] px-2 py-1 text-[12.5px]"
            placeholder="שעות חדר כושר"
            value={gym}
            onChange={(e) => setGym(e.target.value)}
          />
        </div>
      )}
      <input
        className="mb-2 w-full rounded-lg border border-[#DFEBFA] px-2 py-1 text-[12.5px]"
        placeholder="הערה (למשל: רחצה נפרדת - נשים 13:00-15:00)"
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />
      <div className="flex gap-2">
        <button
          onClick={() => {
            onSave(closed ? { closed: true, note } : { pool, gym, note })
            onClose()
          }}
          className="rounded-lg bg-[#033555] px-3 py-1.5 text-[12px] font-bold text-white"
        >
          שמור חריגה
        </button>
        <button
          onClick={() => {
            onSave(null) // clear exception, back to weekly default
            onClose()
          }}
          className="rounded-lg border border-[#DFEBFA] px-3 py-1.5 text-[12px] font-bold text-[#5b7b8f]"
        >
          אפס לברירת מחדל
        </button>
        <button onClick={onClose} className="rounded-lg px-3 py-1.5 text-[12px] font-bold text-[#5b7b8f]">
          ביטול
        </button>
      </div>
    </div>
  )
}

export default function MonthlyHours() {
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [schedule, setSchedule] = useState(null)
  const [error, setError] = useState(null)
  const [editingDate, setEditingDate] = useState(null)
  const [saveMsg, setSaveMsg] = useState(null)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  useEffect(() => {
    getSchedule()
      .then(setSchedule)
      .catch((e) => setError(e.message))
  }, [])

  if (error) return <div className="text-[13.5px] text-[#C6431E]">שגיאה: {error}</div>
  if (!schedule) return <div className="text-[13.5px] text-[#5b7b8f]">טוען לוח זמנים...</div>

  const days = daysInRange(schedule.start_date, schedule.end_date)

  // schedule_weekly_default_set has no single natural row (it's a per-day
  // table) — anchor on the first visible day matching that weekday.
  const weeklyDefaultAnchorDate =
    proposal?.anchor?.kind === 'weekly_default'
      ? days.find((d) => (d.getDay() + 6) % 7 === proposal.anchor.weekday)
      : null
  const weeklyDefaultAnchorIso = weeklyDefaultAnchorDate ? isoDate(weeklyDefaultAnchorDate) : null

  function setException(dateIso, value) {
    setSchedule((prev) => {
      const next = structuredClone(prev)
      if (value === null) {
        delete next.exceptions[dateIso]
      } else {
        next.exceptions[dateIso] = value
      }
      return next
    })
    setSaveMsg(null)
  }

  async function handleSaveDraft() {
    try {
      await saveSchedule(schedule)
      setSaveMsg('טיוטה נשמרה')
    } catch (e) {
      setError(e.message)
    }
  }

  async function handlePublish() {
    try {
      await saveSchedule(schedule)
      await publishSchedule()
      setSaveMsg('פורסם ועודכן אצל הבוט')
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">
          טבלת שעות חודשית — {schedule.hebrew_month} {schedule.year}
        </h1>
        <div className="flex items-center gap-2">
          {saveMsg && <span className="text-[12.5px] font-bold text-[#1f8a44]">✓ {saveMsg}</span>}
          <a
            href="/api/schedule/export"
            className="rounded-lg border border-[#DFEBFA] bg-white px-3.5 py-2 text-[12.5px] font-bold text-[#3E87B7] hover:bg-[#F5FAFE]"
          >
            ייצוא
          </a>
          <button
            onClick={handleSaveDraft}
            className="rounded-lg border border-[#DFEBFA] bg-white px-3.5 py-2 text-[12.5px] font-bold text-[#3E87B7] hover:bg-[#F5FAFE]"
          >
            שמור טיוטה
          </button>
          <button
            onClick={handlePublish}
            className="rounded-lg bg-[#21C2F8] px-3.5 py-2 text-[12.5px] font-bold text-[#033555] hover:bg-[#0fb3ea]"
          >
            פרסם ועדכן את הבוט
          </button>
        </div>
      </div>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">
        ברירת המחדל מבוססת על שעות השבוע הרגילות — עריכה נדרשת רק לימים שחורגים ממנה. "פרסם" שולח את הלוח לבוט; "שמור טיוטה" שומר בלי לעדכן אותו.
      </p>

      {proposal?.anchor?.kind === 'schedule_publish' && (
        <div className="mb-5">
          <ScheduleSuggestion proposal={proposal} pending={pending} spanClass="" />
        </div>
      )}

      <div className="overflow-hidden rounded-2xl border border-[#DFEBFA] bg-white">
        <div
          className="grid gap-2 bg-[#F5FAFE] px-4.5 py-3 text-[11.5px] font-bold text-[#3E87B7]"
          style={{ gridTemplateColumns: '100px 90px 1fr 90px' }}
        >
          <div>תאריך</div>
          <div>יום</div>
          <div>שעות</div>
          <div></div>
        </div>
        {days.map((d) => {
          const iso = isoDate(d)
          const weekday = d.getDay()
          const weekdayDefault = schedule.weekly_defaults[String((weekday + 6) % 7)] || {}
          const exception = schedule.exceptions[iso]
          const isEditing = editingDate === iso

          return (
            <div key={iso} className="grid gap-2 border-t border-[#F0F6FB] px-4.5 py-3 text-[13px]" style={{ gridTemplateColumns: '100px 90px 1fr 90px' }}>
              <div className="font-semibold">{d.getDate()}.{d.getMonth() + 1}</div>
              <div className="text-[#5b7b8f]">{HEBREW_WEEKDAYS[weekday]}</div>
              <div>
                {exception ? (
                  exception.closed ? (
                    <span className="font-bold text-[#C6431E]">סגור{exception.note ? ` — ${exception.note}` : ''}</span>
                  ) : (
                    <span className="font-bold text-[#033555]">
                      בריכה {exception.pool || weekdayDefault.pool} · חדר כושר {exception.gym || weekdayDefault.gym}
                      {exception.note && <span className="ms-2 font-normal text-[#5b7b8f]">{exception.note}</span>}
                    </span>
                  )
                ) : (
                  <span className="text-[#5b7b8f]">
                    ברירת מחדל — בריכה {weekdayDefault.pool} · חדר כושר {weekdayDefault.gym}
                  </span>
                )}
              </div>
              <div>
                <button
                  onClick={() => setEditingDate(isEditing ? null : iso)}
                  className="rounded-lg border border-[#DFEBFA] bg-[#F5FAFE] px-2.5 py-1 text-[11px] font-bold text-[#3E87B7] hover:bg-[#DFEBFA]"
                >
                  ערוך
                </button>
              </div>
              {isEditing && (
                <DayEditor
                  date={iso}
                  weekdayDefault={weekdayDefault}
                  exception={exception}
                  onSave={(value) => setException(iso, value)}
                  onClose={() => setEditingDate(null)}
                />
              )}
              {proposal?.anchor?.kind === 'schedule_day' && proposal.anchor.date === iso && (
                <ScheduleSuggestion proposal={proposal} pending={pending} />
              )}
              {iso === weeklyDefaultAnchorIso && (
                <ScheduleSuggestion proposal={proposal} pending={pending} />
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
