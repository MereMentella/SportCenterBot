// The app's single icon set. Before this, iconography was typed characters
// (✓ ✕ ⚠ → ← › ·), coloured dots standing in for nav icons, and a bell that
// was an empty bordered <div>. Mixing glyph shapes/weights like that is one
// of the clearest "not designed" tells, so: one set, one stroke weight, one
// geometry, everything on currentColor so it inherits from its container.
//
// Line icons only — never mix line and filled in one set (the one exception
// convention allows is a filled variant for an active tab, which this app
// doesn't need since the nav uses a background pill for active state).

const PATHS = {
  // --- nav ---
  book: (
    <>
      <path d="M12 6.6S10 4.6 6.5 4.6c-1.5 0-2.5.3-2.5.3v13.4s1-.3 2.5-.3c3.5 0 5.5 2 5.5 2" />
      <path d="M12 6.6S14 4.6 17.5 4.6c1.5 0 2.5.3 2.5.3v13.4s-1-.3-2.5-.3c-3.5 0-5.5 2-5.5 2" />
      <path d="M12 6.6V20" />
    </>
  ),
  chat: <path d="M20.5 11.7a8.2 8.2 0 0 1-8.5 8.1 8.9 8.9 0 0 1-3.8-.8L3.5 20.5l1.4-4.4a7.8 7.8 0 0 1-1.4-4.4A8.2 8.2 0 0 1 12 3.6a8.2 8.2 0 0 1 8.5 8.1z" />,
  graduation: (
    <>
      <path d="M12 4 2.5 8.7 12 13.4l9.5-4.7L12 4z" />
      <path d="M6.4 11v4.6c0 1.5 2.5 2.7 5.6 2.7s5.6-1.2 5.6-2.7V11" />
      <path d="M21.5 8.7v5.1" />
    </>
  ),
  calendar: (
    <>
      <path d="M5.5 5h13a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z" />
      <path d="M7.5 3v4M16.5 3v4M3.5 10h17" />
    </>
  ),
  clock: (
    <>
      <path d="M12 20.8a8.8 8.8 0 1 0 0-17.6 8.8 8.8 0 0 0 0 17.6z" />
      <path d="M12 7.4V12l3.1 2" />
    </>
  ),
  megaphone: (
    <>
      <path d="M3.5 10.6v2.8a1 1 0 0 0 1 1h1.8l4.6 3.4a.9.9 0 0 0 1.5-.75V6.95a.9.9 0 0 0-1.5-.75L6.3 9.6H4.5a1 1 0 0 0-1 1z" />
      <path d="M16.4 9.3a3.8 3.8 0 0 1 0 5.4" />
      <path d="M19 6.7a7.5 7.5 0 0 1 0 10.6" />
    </>
  ),

  // --- chrome / actions ---
  search: (
    <>
      <path d="M11 18.6a7.8 7.8 0 1 0 0-15.6 7.8 7.8 0 0 0 0 15.6z" />
      <path d="M20.8 20.8 16.5 16.5" />
    </>
  ),
  bell: (
    <>
      <path d="M18 9.2a6 6 0 1 0-12 0c0 4.8-2 6.3-2 6.3h16s-2-1.5-2-6.3z" />
      <path d="M13.7 18.9a2 2 0 0 1-3.4 0" />
    </>
  ),
  check: <path d="M4.8 12.6 9.6 17.4 19.2 6.6" />,
  close: <path d="M6.2 6.2 17.8 17.8M17.8 6.2 6.2 17.8" />,
  warning: (
    <>
      <path d="M12 4.4 2.9 20a1 1 0 0 0 .87 1.5h16.46A1 1 0 0 0 21.1 20L12 4.4z" />
      <path d="M12 10v4.4" />
      <path d="M12 17.9h.01" />
    </>
  ),
  trash: (
    <>
      <path d="M3.5 6.2h17" />
      <path d="M8.4 6.2V4.5a1.8 1.8 0 0 1 1.8-1.8h3.6a1.8 1.8 0 0 1 1.8 1.8v1.7" />
      <path d="M18.6 6.2 17.7 19.6a1.9 1.9 0 0 1-1.9 1.7H8.2a1.9 1.9 0 0 1-1.9-1.7L5.4 6.2" />
      <path d="M10.2 10.7v6M13.8 10.7v6" />
    </>
  ),
  plus: <path d="M12 5.2v13.6M5.2 12h13.6" />,
  send: <path d="M19 12H5.4M11.4 18.6 4.8 12l6.6-6.6" />,
  sparkle: (
    <>
      <path d="m11.5 3.4 1.85 4.85L18.2 10.1l-4.85 1.85L11.5 16.8 9.65 11.95 4.8 10.1l4.85-1.85L11.5 3.4z" />
      <path d="m18.4 15.6.83 2.17 2.17.83-2.17.83-.83 2.17-.83-2.17-2.17-.83 2.17-.83.83-2.17z" />
    </>
  ),
  printer: (
    <>
      <path d="M6.8 9.2V4.2h10.4v5" />
      <path d="M6.8 17.6H4.6a1.9 1.9 0 0 1-1.9-1.9v-4.6a1.9 1.9 0 0 1 1.9-1.9h14.8a1.9 1.9 0 0 1 1.9 1.9v4.6a1.9 1.9 0 0 1-1.9 1.9h-2.2" />
      <path d="M6.8 14.4h10.4v5.4H6.8z" />
    </>
  ),
  refresh: (
    <>
      <path d="M20.4 12a8.4 8.4 0 1 1-2.46-5.94" />
      <path d="M20.4 3.9v4.9h-4.9" />
    </>
  ),
  chevronLeft: <path d="M14.8 5.8 8.6 12l6.2 6.2" />,
  chevronRight: <path d="M9.2 5.8 15.4 12l-6.2 6.2" />,
  chevronDown: <path d="M5.8 9.2 12 15.4l6.2-6.2" />,
  pencil: <path d="M4 20h4.2L19 9.2a2.97 2.97 0 0 0-4.2-4.2L4 15.8V20z" />,
  copy: (
    <>
      <path d="M9.5 9.5h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z" />
      <path d="M5.5 14.5h-1a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </>
  ),
  // Complaints' color-rules manager (08-16) — a tag/label shape, since a
  // rule is essentially a named category applied to matching rows.
  tag: (
    <>
      <path d="M11.3 4H6.5a2.5 2.5 0 0 0-2.5 2.5v4.8c0 .66.26 1.3.73 1.77l8.7 8.7a2.5 2.5 0 0 0 3.54 0l4.8-4.8a2.5 2.5 0 0 0 0-3.54l-8.7-8.7A2.5 2.5 0 0 0 11.3 4z" />
      <path d="M8.8 8.8h.01" />
    </>
  ),
}

export default function Icon({ name, className = 'h-4 w-4', strokeWidth = 1.7 }) {
  const paths = PATHS[name]
  if (!paths) return null
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`shrink-0 ${className}`}
      aria-hidden="true"
    >
      {paths}
    </svg>
  )
}
