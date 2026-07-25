import { complaintsData } from '../../data/dashboardData'

const cols = '110px 120px 90px 90px 1fr 90px 90px'

export default function Complaints() {
  return (
    <div>
      <h1 className="m-0 mb-1 text-2xl font-extrabold">פניות ציבור</h1>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">פניות שנרשמו על ידי הבוט מפניות חברים.</p>

      <div className="overflow-hidden rounded-2xl border border-[#DFEBFA] bg-white">
        <div
          className="grid gap-2 bg-[#F5FAFE] px-4.5 py-3 text-[11.5px] font-bold text-[#3E87B7]"
          style={{ gridTemplateColumns: cols }}
        >
          <div>שם</div>
          <div>טלפון</div>
          <div>תאריך</div>
          <div>קטגוריה</div>
          <div>פרטים</div>
          <div>סטטוס</div>
          <div>מטופל ע"י</div>
        </div>
        {complaintsData.map((c) => (
          <div
            key={c.name + c.date}
            className="grid items-center gap-2 border-t border-[#F0F6FB] px-4.5 py-3.5 text-[13px] hover:bg-[#FBFDFF]"
            style={{ gridTemplateColumns: cols }}
          >
            <div className="font-semibold">{c.name}</div>
            <div className="text-[#5b7b8f]">{c.phone}</div>
            <div className="text-[#5b7b8f]">{c.date}</div>
            <div className="flex items-center gap-1.5">
              <span className="h-1.75 w-1.75 rounded-full" style={{ background: c.color }} />
              {c.category}
            </div>
            <div className="text-[#5b7b8f]">{c.details}</div>
            <div>
              <span
                className="rounded-full px-2.5 py-0.5 text-[11.5px] font-bold"
                style={{ background: c.statusBg, color: c.statusText }}
              >
                {c.statusLabel}
              </span>
            </div>
            <div className="text-[#5b7b8f]">{c.handler}</div>
          </div>
        ))}
      </div>
    </div>
  )
}
