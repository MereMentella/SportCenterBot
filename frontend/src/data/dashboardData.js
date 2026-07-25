export const navItems = [
  { id: 'kb', label: 'מאגר ידע', color: '#21C2F8' },
  { id: 'complaints', label: 'פניות ציבור', color: '#E4572E' },
  { id: 'referrals', label: 'אקדמיה והפניות', color: '#F2994A' },
  { id: 'hours', label: 'טבלת שעות חודשית', color: '#27AE60' },
  { id: 'special', label: 'הודעות מיוחדות', color: '#F2C94C' },
]

export const facilities = {
  pool: {
    name: 'בריכה',
    hours: [
      ['ראשון - חמישי', '06:00–21:00'],
      ['שישי', '06:00–15:00'],
      ['שבת', '08:00–13:00 (חוגי שחייה בנפרד)'],
    ],
    pricing: [
      ['מנוי חודשי', '₪220'],
      ['כרטיסייה 10 כניסות', '₪380'],
      ['כניסה יומית', '₪45'],
    ],
    policies: [
      'ילדים מתחת לגיל 8 חייבים בליווי מבוגר בבריכה',
      'חובת מקלחת לפני הכניסה למים',
      'כניסה עם כובע שחייה בלבד',
    ],
  },
  gym: {
    name: 'חדר כושר',
    hours: [
      ['ראשון - חמישי', '06:00–22:30'],
      ['שישי', '06:00–16:00'],
      ['שבת', '08:00–14:00'],
    ],
    pricing: [
      ['מנוי חודשי', '₪180'],
      ['מנוי שנתי', '₪1,650'],
      ['כניסה בודדת', '₪40'],
    ],
    policies: [
      'גיל כניסה מינימלי: 16',
      'נדרש אישור רופא לבני 60 ומעלה',
      'חובת נעליים סגורות ומגבת אישית',
    ],
  },
  tennis: {
    name: 'טניס',
    hours: [['ראשון - שבת', '07:00–22:00 (בהזמנה מראש)']],
    pricing: [
      ['שעת מגרש - חבר מנוי', '₪60'],
      ['שעת מגרש - אינו חבר', '₪90'],
      ['השכרת ציוד', '₪20'],
    ],
    policies: [
      '4 מגרשים פתוחים, הזמנה בטלפון או באפליקציה',
      'ביטול הזמנה עד 4 שעות מראש ללא חיוב',
    ],
  },
  general: {
    name: 'כללי',
    hours: [
      ['משרד קבלה, א׳-ה׳', '08:00–18:00'],
      ['משרד קבלה, שישי', '08:00–14:00'],
    ],
    pricing: [],
    policies: ['כתובת: רחוב הספורט 12, מודיעין', 'טלפון מרכז: 08-1234567'],
    contacts: [
      ['אקדמיית שחייה "דולפינים"', '052-1112222'],
      ['פארק מים אביב', '08-9998877'],
      ['בריכה טיפולית הידרו-פיט', '052-3334444'],
    ],
  },
}

export const complaintsData = [
  { name: 'דני לוי', phone: '050-1234567', date: '21.07.2026', category: 'תחזוקה', color: '#F2994A', details: 'מקלחות בחדר ההלבשה לא חמות', status: 'open', statusLabel: 'פתוח', statusBg: '#FDEDE9', statusText: '#C6431E', handler: '—' },
  { name: 'מיכל אברהם', phone: '054-9876543', date: '20.07.2026', category: 'שירות', color: '#3E87B7', details: 'זמן המתנה ארוך בקבלה', status: 'resolved', statusLabel: 'טופל', statusBg: '#DFEBFA', statusText: '#033555', handler: 'רותם' },
  { name: 'אורי כהן', phone: '052-4445566', date: '19.07.2026', category: 'תשלום', color: '#E4572E', details: 'חויב פעמיים על המנוי החודשי', status: 'resolved', statusLabel: 'טופל', statusBg: '#DFEBFA', statusText: '#033555', handler: 'יעל' },
  { name: 'שירה גל', phone: '058-2223344', date: '19.07.2026', category: 'אחר', color: '#27AE60', details: 'בקשה להוספת שיעורי פילאטיס בבוקר', status: 'open', statusLabel: 'פתוח', statusBg: '#FDEDE9', statusText: '#C6431E', handler: '—' },
  { name: 'רון שגיא', phone: '050-7778899', date: '17.07.2026', category: 'תחזוקה', color: '#F2994A', details: 'תא נעילה #34 לא נסגר', status: 'resolved', statusLabel: 'טופל', statusBg: '#DFEBFA', statusText: '#033555', handler: 'רותם' },
]

export const referralsData = [
  { name: 'אקדמיית שחייה "דולפינים"', phone: '052-1112222', contact: 'איתי בר', notes: 'הפניות לשיעורי שחייה לפעוטות ומתקדמים' },
  { name: 'פארק מים אביב', phone: '08-9998877', contact: 'מוקד שירות', notes: 'הפניה לימי כיף וקייטנות קיץ' },
  { name: 'בריכה טיפולית הידרו-פיט', phone: '052-3334444', contact: 'ד"ר נועה שני', notes: 'הפניות רפואיות לשיקום במים' },
]

export const hoursOverrides = [
  { date: '24.07.2026', day: 'שישי', hours: '06:00–13:00', note: 'ערב תשעה באב - סגירה מוקדמת' },
  { date: '25.07.2026', day: 'שבת', hours: 'סגור', note: 'תשעה באב - המתקן סגור' },
  { date: '01.08.2026', day: 'שבת', hours: '08:00–13:00', note: 'שעות קיץ רגילות' },
  { date: '15.08.2026', day: 'שבת', hours: 'סגור - אירוע פרטי', note: 'הבריכה שמורה לאירוע מהצהריים' },
]

export const specialInstructionsData = [
  { text: 'הבריכה סגורה היום (23.07) לתחזוקה, מהשעה 14:00 ועד סוף היום', priority: 'עדיפות עליונה', dates: '23.07.2026 בלבד', statusLabel: 'פעיל', badgeBg: '#DFF6EA', badgeText: '#1f8a44', borderColor: '#21C2F8' },
  { text: 'חדר הכושר יפעל בשעות מקוצרות בערב יום העצמאות', priority: 'עדיפות עליונה', dates: '—', statusLabel: 'לא פעיל', badgeBg: '#F0F3F6', badgeText: '#5b7b8f', borderColor: '#DFEBFA' },
]

export const agentScenarios = {
  special_instruction: {
    staffMsg: 'הבריכה סגורה היום לתחזוקה מ-14:00, תעדכן את ההודעות המיוחדות',
    agentMsg: 'מעדכן את ההודעות המיוחדות. הנה השינוי המוצע:',
    target: 'special',
    targetLabel: 'הודעות מיוחדות',
    before: 'אין הודעה פעילה כרגע',
    after: 'הבריכה סגורה היום (23.07) לתחזוקה, מהשעה 14:00 ועד סוף היום',
  },
  pool_hours: {
    staffMsg: 'עדכן את שעות הבריכה ביום שישי ל-8 עד 17',
    agentMsg: 'מעדכן את מאגר הידע - בריכה, שעות פעילות. הנה השינוי המוצע:',
    target: 'kb',
    targetLabel: 'מאגר ידע · בריכה',
    before: 'שישי: 06:00–15:00',
    after: 'שישי: 08:00–17:00',
  },
  resolve_complaint: {
    staffMsg: 'סגור את הפנייה של דני לוי, טיפלה בזה יעל',
    agentMsg: 'מאתר את הפנייה של דני לוי במערכת. הנה השינוי המוצע:',
    target: 'complaints',
    targetLabel: 'פניות ציבור · דני לוי',
    before: 'סטטוס: פתוח · מטופל: —',
    after: 'סטטוס: טופל · מטופל: יעל',
  },
}
