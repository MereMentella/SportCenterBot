import { referralsData } from '../../data/dashboardData'

export default function Referrals() {
  return (
    <div>
      <h1 className="m-0 mb-1 text-2xl font-extrabold">אקדמיית שחייה והפניות</h1>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">אנשי קשר חיצוניים להפניית חברים.</p>

      <div className="flex flex-col gap-3">
        {referralsData.map((r) => (
          <div
            key={r.name}
            className="flex items-center justify-between rounded-2xl border border-[#DFEBFA] bg-white px-5 py-4.5"
          >
            <div>
              <div className="mb-0.5 text-[14.5px] font-bold">{r.name}</div>
              <div className="text-[12.5px] text-[#5b7b8f]">
                איש קשר: {r.contact} · {r.notes}
              </div>
            </div>
            <div className="flex items-center gap-3.5">
              <div className="font-bold text-[#033555]">{r.phone}</div>
              <button className="rounded-lg border border-[#DFEBFA] bg-[#F5FAFE] px-3.5 py-1.5 text-xs font-bold text-[#3E87B7] hover:bg-[#DFEBFA]">
                ערוך
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
