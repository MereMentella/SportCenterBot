import { useEffect, useState } from 'react'
import { getKb } from '../../api'

// Referral contacts are real KB data the bot already uses when a member asks about
// the swim academy, the water park, or the therapeutic pool — pulled straight from
// the "פניות ושירותים נוספים" section of בריכה.txt. Editing happens on the מאגר ידע
// tab (single source of truth); this view is a focused read of the same data.
function findReferralSection(kb) {
  const pool = kb.topics.find((t) => t.file === 'בריכה.txt')
  return pool?.sections.find((s) => s.headers?.[0] === 'פניות ושירותים נוספים:')
}

export default function Referrals() {
  const [items, setItems] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    getKb()
      .then((kb) => setItems(findReferralSection(kb)?.items ?? []))
      .catch((e) => setError(e.message))
  }, [])

  return (
    <div>
      <h1 className="m-0 mb-1 text-2xl font-extrabold">אקדמיה והפניות</h1>
      <p className="m-0 mb-5 text-[13.5px] text-[#3E87B7]">
        אנשי קשר חיצוניים להפניית חברים. נתונים אלה נלקחים ישירות ממאגר הידע (בריכה) — לעריכה עברו ללשונית "מאגר ידע".
      </p>

      {error && <div className="text-[13.5px] text-[#C6431E]">שגיאה בטעינת הפניות: {error}</div>}
      {!items && !error && <div className="text-[13.5px] text-[#5b7b8f]">טוען...</div>}

      <div className="flex flex-col gap-3">
        {items?.map((item, i) => (
          <div
            key={i}
            className="rounded-2xl border border-[#DFEBFA] bg-white p-5 text-[13.5px] leading-relaxed"
          >
            {item.text}
          </div>
        ))}
      </div>

      <div className="mt-5 rounded-2xl border border-dashed border-[#DFEBFA] bg-[#F5FAFE] p-5 text-[13.5px] text-[#5b7b8f]">
        ניהול האקדמיה (משתתפים, שיעורים פרטיים, מדריכי שחייה) נמצא כרגע רק ב-Drive של מנהל האקדמיה — טרם משולב כאן.
        לתאם עם המנהל הרלוונטי אם הוא רוצה שזה יעבור למערכת הזו.
      </div>
    </div>
  )
}
