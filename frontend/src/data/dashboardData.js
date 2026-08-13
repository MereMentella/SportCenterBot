// `icon` replaces the old per-item `color` — the sidebar used six coloured
// dots as a stand-in for iconography, which encoded nothing (the comment in
// index.css said as much: "no other semantic meaning"). Real icons name the
// section; colour is now carried by the active state alone.
export const navItems = [
  { id: 'kb', label: 'מאגר ידע', icon: 'book' },
  { id: 'complaints', label: 'פניות ציבור', icon: 'chat' },
  { id: 'referrals', label: 'אקדמיה והפניות', icon: 'graduation' },
  { id: 'hours', label: 'טבלת שעות חודשית', icon: 'calendar' },
  { id: 'shifts', label: 'משמרות קבלה', icon: 'clock' },
  { id: 'special', label: 'הודעות מיוחדות', icon: 'megaphone' },
]
