import { hoursOverrides } from '../../data/dashboardData'

const cols = '120px 100px 160px 1fr'

export default function MonthlyHours() {
  return (
    <div>
      <h1 className="m-0 mb-1 text-2xl font-extrabold">טבלת שעות חודשית</h1>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">
        חריגות שעות לתאריכים ספציפיים — גוברות על שעות הפעילות הרגילות במאגר הידע.
      </p>

      <div className="overflow-hidden rounded-2xl border border-[#DFEBFA] bg-white">
        <div
          className="grid gap-2 bg-[#F5FAFE] px-4.5 py-3 text-[11.5px] font-bold text-[#3E87B7]"
          style={{ gridTemplateColumns: cols }}
        >
          <div>תאריך</div>
          <div>יום</div>
          <div>שעות חריגות</div>
          <div>הערה</div>
        </div>
        {hoursOverrides.map((h) => (
          <div
            key={h.date}
            className="grid items-center gap-2 border-t border-[#F0F6FB] px-4.5 py-3.5 text-[13px] hover:bg-[#FBFDFF]"
            style={{ gridTemplateColumns: cols }}
          >
            <div className="font-semibold">{h.date}</div>
            <div className="text-[#5b7b8f]">{h.day}</div>
            <div className="font-bold text-[#033555]">{h.hours}</div>
            <div className="text-[#5b7b8f]">{h.note}</div>
          </div>
        ))}
      </div>
    </div>
  )
}
