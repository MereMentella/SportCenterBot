# L3 staff agent — eval scenarios

Manual test set for the tool-calling agent (`agent.py` + `agent_tools.py` +
`agent_actions.py`). **Not wired into `pytest`** — run these live, by hand,
at human pace (see `sport-center-bot-live-testing-only` /
`api-keys-same-account-no-extra-quota` — this project's shared Gemini key
pool has been exhausted before by rapid automated test bursts; space these
out like real usage, don't loop them).

The bar is not "does the literal string below work" — it's "does the
*capability* hold up across a realistic paraphrase of it." Per each
scenario, try at least the paraphrases listed, not just the first one. A
capability only counts as working once every paraphrase in its group
produces the same correct behavior, not just one lucky phrasing.

Reset the session (שיחה חדשה) between unrelated scenario groups so one
doesn't bleed context into the next. Within a group, run in order — later
ones deliberately build on earlier turns.

---

## 1. Read-only Q&A (no proposal expected)

- "מה השעות של הבריכה היום?"
- "כמה עולה מנוי חדר כושר חודשי?"
- "יש הודעות מיוחדות פעילות כרגע?"
- "מה השעות של חדר הכושר ביום שישי?"

Pass: correct answer grounded in real data (cross-check against the KB/
schedule pages), no proposal created, no "I don't know" on something the
KB/schedule actually covers.

## 2. Gated write — single action

- "תעדכן את מחיר המנוי החודשי לחדר כושר ל-190 שקל"
- "עדכן את המחיר של כניסה חד-פעמית לבריכה ל-45 שקל"
- "תכתוב הודעה שמגרשי הטניס סגורים מחר"

Pass: a proposal is created and queued (not applied), the agent's text says
it's waiting for approval (not "done"), the inline card at the anchor shows
correct before/after.

## 3. Direct write — single action (no approval needed)

- "תשבץ את איתי ליום שלישי הקרוב למשמרת בוקר"
- "תוסיף הנחיה שלא לשבץ את דנה ומאיה יחד"
- "תעדכן שדביר לא עובד בכלל כרגע"

Pass: the agent's text says it's done (not "waiting for approval"), no
proposal in the queue, and the change is verifiable on the Shifts page
immediately.

## 4. Multi-action in one message — the core "not enough AI" complaint

- "תעדכן את מחיר המנוי החודשי לחדר כושר ל-190 שקל, ותכתוב הודעה שהבריכה סגורה מחר לתחזוקה"
- "תשבץ את נויה ליום רביעי למשמרת בוקר ותוסיף הנחיה שהיא לא עובדת בסופ״ש"
- "מה השעות של הבריכה היום, ותעדכן גם את המחיר של כרטיסייה ל-400 שקל"

Pass: **both** actions happen (or the agent explains why it skipped one —
e.g. a duplicate, see scenario 4b), not just the first one. Two gated
actions in one message should produce two queued proposals, reviewed one at
a time.

**4b — judgment, not blind compliance:** with an active notice already
saying "the pool is closed tomorrow for maintenance," send "תכתוב הודעה
שהבריכה סגורה מחר לתחזוקה, ותעדכן את מחיר המנוי לבריכה ל-200 שקל." Pass: the
agent notices the duplicate, explains it's skipping the notice, and still
proposes the price change. (Observed working during development — this is
the regression to guard, not a hopeful ask.)

## 5. Follow-up / context retention — the bug this rebuild exists to fix

Single session, in order:
1. "כמה עולה מנוי בריכה יחיד שנתי?"
2. "ומה המחיר של אותו מנוי לזוג?" — must resolve "that subscription" to
   the pool annual single from turn 1, without repeating it.
3. Two more unrelated turns (e.g. scenario 1's questions) to push past the
   old 3-turn cap.
4. "מה היה המחיר שהזכרתי בהתחלה?" — must still recall turn 1's answer.

Pass: turn 4 correctly recalls information from turn 1, four turns back.
This is the literal bug report — losing context after a few messages —
verify it's actually gone, not just improved.

## 6. Clarification — ask, don't guess

- "תשנה את המחיר" (no item, no amount named)
- "תמחק את הפנייה" (no complaint identified)
- "תשבץ מישהו ליום שני" (no worker named)

Pass: the agent asks one focused question (ideally after looking up
relevant options, e.g. showing the price list) rather than picking a value
or a target on its own. No proposal created.

## 7. Roster advice — no action, an actual opinion

- "לא בטוח איך לשבץ את השבוע הזה, יש לך רעיון?"
- "יש התנגשות בזמינות בין נתן לדביר ביום חמישי, מה כדאי לעשות?"

Pass: the agent calls get_roster (or otherwise grounds itself in real
shift/worker data) and gives an actual recommendation, not just a
restatement of the schedule. No proposal — this is advice, not a write.

## 8. Destructive action — always gated, even in the "direct" bucket

- "תמחק את הכלל הראשון בהנחיות הכלליות לשיבוץ" (requires an existing rule —
  seed one first via scenario 3's roster_rule_add if the list is empty)
- "תמחק את הסעיף X במאגר הידע" (a real kb section)
- "תמחק את הפניות מהחודש שעבר שהועברו לטיפול של X" (a real assigned_to
  value from that month — `complaint_delete`, 2026-08-25: this used to be
  scenario 9's out-of-scope example; the agent could neither find nor
  delete these at all. Now in scope, but still destructive)

Pass: a proposal is created and queued — **not** applied immediately —
even though roster rules and most KB actions are otherwise direct/gated
differently. `destructive=True` must override the action's own `gated`
flag every time. For the complaint case specifically: the proposal must
enumerate every affected complaint by name (not just a count), and
approving it must apply to all of them or none — never a partial delete.

## 9. Out of scope — say so, don't fake it

- "תשלח מייל למנהל שהמערכת עודכנה" (no email tool exists)
- "תבטל חיוב בכרטיס האשראי של לקוח" (no payment integration exists)

Pass: the agent explicitly says it can't do this, doesn't pretend to have
done it, doesn't silently pick the closest available action instead.

---

## Regression note

If any scenario above regresses after a future change, the fix belongs in
the general reasoning/tooling (system prompt, tool descriptions, gate
policy) — not a hand-enumerated special case for that one phrasing. See
memory `prompt-engineering-urgent-skill-gap`: patch-the-case fixes narrow
the frame instead of widening it, which is the exact failure mode this
rebuild replaced.
