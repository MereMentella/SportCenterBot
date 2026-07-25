import { useState } from 'react'
import { facilities } from '../../data/dashboardData'

const facilityIds = ['pool', 'gym', 'tennis', 'general']

function Card({ title, children }) {
  return (
    <div className="rounded-2xl border border-[#DFEBFA] bg-white p-5">
      <div className="mb-3 flex items-center justify-between">
        <div className="text-[15px] font-bold">{title}</div>
        <button className="rounded-lg border border-[#DFEBFA] bg-[#F5FAFE] px-3 py-1.5 text-xs font-bold text-[#3E87B7] hover:bg-[#DFEBFA]">
          ערוך
        </button>
      </div>
      {children}
    </div>
  )
}

function Row({ label, value, bold }) {
  return (
    <div className="flex justify-between border-b border-[#F0F6FB] py-2.5 text-[13.5px] last:border-0">
      <span className="text-[#5b7b8f]">{label}</span>
      <span className={bold ? 'font-bold text-[#033555]' : 'font-semibold'}>{value}</span>
    </div>
  )
}

export default function KnowledgeBase() {
  const [activeFacility, setActiveFacility] = useState('pool')
  const fac = facilities[activeFacility]

  return (
    <div>
      <h1 className="m-0 mb-1 text-2xl font-extrabold">מאגר ידע</h1>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">
        התוכן שהבוט עונה ממנו לפניות לקוחות. עריכה כאן מתעדכנת אצל הבוט באופן מיידי.
      </p>

      <div className="mb-5.5 flex w-fit gap-2 rounded-xl bg-[#F5FAFE] p-1.5">
        {facilityIds.map((id) => (
          <button
            key={id}
            onClick={() => setActiveFacility(id)}
            className={`rounded-lg px-4.5 py-2 text-[13.5px] font-bold ${
              id === activeFacility ? 'bg-[#033555] text-white' : 'text-[#3E87B7]'
            }`}
          >
            {facilities[id].name}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-4.5">
        <Card title="שעות פעילות">
          {fac.hours.map((row) => (
            <Row key={row[0]} label={row[0]} value={row[1]} bold />
          ))}
        </Card>

        {fac.pricing.length > 0 && (
          <Card title="תמחור">
            {fac.pricing.map((row) => (
              <Row key={row[0]} label={row[0]} value={row[1]} bold />
            ))}
          </Card>
        )}

        {fac.contacts && (
          <Card title="יצירת קשר והפניות">
            {fac.contacts.map((row) => (
              <Row key={row[0]} label={row[0]} value={row[1]} />
            ))}
          </Card>
        )}

        <div className="col-span-2 rounded-2xl border border-[#DFEBFA] bg-white p-5">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-[15px] font-bold">מדיניות ונהלים</div>
            <button className="rounded-lg border border-[#DFEBFA] bg-[#F5FAFE] px-3 py-1.5 text-xs font-bold text-[#3E87B7] hover:bg-[#DFEBFA]">
              ערוך
            </button>
          </div>
          {fac.policies.map((policy) => (
            <div key={policy} className="flex gap-2 py-1.5 text-[13.5px] leading-relaxed">
              <span className="font-extrabold text-[#21C2F8]">·</span>
              <span>{policy}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
