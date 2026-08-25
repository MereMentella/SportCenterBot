// Frontend mirror of roster_render.py's cell-resolution + week-alignment
// rules — kept in one place, same as scheduleUtils.js does for the
// facility-hours schedule, so the grid, the print sheet, and the agent's
// before/after diffs can never drift apart on the merge rule.

import { toUTCDate, addUTCDays, isoOfUTC } from './scheduleUtils'

export const HEBREW_WEEKDAYS_UTC = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת'] // getUTCDay() order, Sun=0

// A cell is {slot: id} | {custom: text} | null|undefined (empty).
export function resolveCellText(cell, shiftSlots) {
  if (!cell) return ''
  if (cell.slot) {
    const slot = shiftSlots.find((s) => s.id === cell.slot)
    return slot ? slot.time : cell.slot
  }
  if (cell.custom !== undefined && cell.custom !== null) return cell.custom
  return ''
}

// Sunday-of(date), UTC — matches roster_render.sunday_of's (weekday()+1)%7
// formula, expressed against getUTCDay() (Sun=0..Sat=6) instead of Python's
// weekday() (Mon=0..Sun=6): days-since-Sunday is simply getUTCDay() here.
export function sundayOfUTC(date) {
  return addUTCDays(date, -date.getUTCDay())
}

export function weekDatesUTC(sundayIso) {
  const start = toUTCDate(sundayIso)
  return Array.from({ length: 7 }, (_, i) => addUTCDays(start, i))
}

export function shiftWeek(sundayIso, deltaWeeks) {
  return isoOfUTC(addUTCDays(toUTCDate(sundayIso), deltaWeeks * 7))
}

export function todaySundayIso() {
  const now = new Date()
  const utcToday = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()))
  return isoOfUTC(sundayOfUTC(utcToday))
}

// LOCAL date, not new Date().toISOString() (UTC) — same correctness note as
// scheduleUtils.todayIsoLocal: that would highlight/lock the wrong column
// for any local time before 03:00 in Israel. Used to tell today's roster
// column apart from already-passed ones.
export function todayIsoUTC() {
  const now = new Date()
  const utcToday = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()))
  return isoOfUTC(utcToday)
}
