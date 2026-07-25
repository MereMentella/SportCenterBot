import { specialInstructionsData } from '../../data/dashboardData'

export default function SpecialInstructions() {
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">הודעות מיוחדות</h1>
        <button className="rounded-lg bg-[#21C2F8] px-4 py-2.5 text-[13px] font-bold text-[#033555] hover:bg-[#0fb3ea]">
          + הודעה חדשה
        </button>
      </div>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">
        הודעות זמניות שהבוט מציב מעל כל תוכן אחר במאגר הידע.
      </p>

      <div className="flex flex-col gap-3">
        {specialInstructionsData.map((s) => (
          <div
            key={s.text}
            className="flex items-start justify-between gap-4 rounded-2xl border-[1.5px] bg-white px-5 py-4.5"
            style={{ borderColor: s.borderColor }}
          >
            <div className="flex-1">
              <div className="mb-1.5 flex items-center gap-2">
                <span
                  className="rounded-full px-2.5 py-0.5 text-[11px] font-bold"
                  style={{ background: s.badgeBg, color: s.badgeText }}
                >
                  {s.statusLabel}
                </span>
                <span className="text-[11.5px] text-[#5b7b8f]">
                  {s.priority} · תקף: {s.dates}
                </span>
              </div>
              <div className="text-[14.5px] font-semibold leading-relaxed">{s.text}</div>
            </div>
            <button className="shrink-0 rounded-lg border border-[#DFEBFA] bg-[#F5FAFE] px-3.5 py-1.5 text-xs font-bold text-[#3E87B7] hover:bg-[#DFEBFA]">
              ערוך
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
