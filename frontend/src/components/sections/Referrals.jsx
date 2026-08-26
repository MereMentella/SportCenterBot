import { useEffect, useState } from 'react'
import { getKb } from '../../api'
import Alert from '../ui/Alert'
import Card from '../ui/Card'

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
      <p className="m-0 mb-5 text-sm text-ink-muted">
        אנשי קשר חיצוניים להפניית חברים. נתונים אלה נלקחים ישירות ממאגר הידע (בריכה) — לעריכה עברו ללשונית "מאגר ידע".
      </p>

      {error && <Alert tone="danger">שגיאה בטעינת הפניות: {error}</Alert>}
      {!items && !error && (
        <div className="flex flex-col gap-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <Card key={i}>
              <div className="h-4 w-2/3 animate-pulse rounded bg-surface-sunken" />
            </Card>
          ))}
        </div>
      )}

      <div className="flex flex-col gap-3">
        {items?.map((item, i) => (
          <Card key={i} className="text-sm leading-relaxed">
            {item.text}
          </Card>
        ))}
      </div>

      <div className="mt-5 rounded-xl border border-dashed border-border bg-surface p-5 text-sm text-ink-subtle">
        ניהול האקדמיה (משתתפים, שיעורים פרטיים, מדריכי שחייה) נמצא כרגע רק ב-Drive של מנהל האקדמיה — טרם משולב כאן.
        לתאם עם המנהל הרלוונטי אם הוא רוצה שזה יעבור למערכת הזו.
      </div>
    </div>
  )
}
