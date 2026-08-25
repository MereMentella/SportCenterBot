"""
test_agent_context.py

Regression guard for the agent's KB shortlister — no LLM, no network, runs in
under a second. Exists because a real bug shipped silently: even a perfectly
spelled gym query ("מה המחיר של חדר כושר") returned a pool-dominated
shortlist, because topic/section were never scored, only an item's own text.
The fix lives in agent_context.py (haystack(), _normalize_tokens); this file
is what keeps it from regressing.

2026-08-25: kb_item_text (a hand-picked field list: topic/section/label/
text/value, notably missing price/discounted) and the public shortlist()
were replaced by haystack() (every non-structural field on a record,
generically) and private _shortlist() — the fix for a bug class where a
field simply absent from a hand-maintained list was invisible to search.
"""

import agent_context


def test_normalize_strips_gershayim_and_folds_final_letters():
    assert agent_context._normalize_tokens('חד"כ') == agent_context._normalize_tokens("חדכ")
    assert agent_context._normalize_tokens("חד״כ") == agent_context._normalize_tokens("חדכ")


def test_normalize_expands_slang_to_canonical_topic():
    for slang in ["חדכ", "מכון", "גים"]:
        tokens = agent_context._normalize_tokens(slang)
        assert "חדר" in tokens and "כושר" in tokens, f"{slang!r} should expand to חדר+כושר, got {tokens}"
    assert "בריכה" in agent_context._normalize_tokens("שחייה")
    assert "בריכה" in agent_context._normalize_tokens("מסלולים")


def test_normalize_strips_common_prefix():
    assert "חדר" in agent_context._normalize_tokens("בחדר")
    assert "כושר" in agent_context._normalize_tokens("הכושר")
    assert "בריכה" in agent_context._normalize_tokens("לבריכה")


def test_normalize_drops_stopwords_and_short_tokens():
    tokens = agent_context._normalize_tokens("מה זה של על")
    assert not tokens


def test_haystack_includes_topic_and_section():
    item = {"topic": "חדר כושר 🏋️", "section": "גיל כניסה", "text": "14 ומעלה בלבד"}
    text = agent_context.haystack(item)
    assert "חדר כושר" in text
    assert "14 ומעלה" in text


def test_haystack_includes_price_and_discounted():
    """The inverse of the topic/section bug this file exists for: a query
    naming a shekel figure must be able to find a structured price item —
    kb_item_text (the function this replaced) joined topic/section/label/
    text/value but never price/discounted, so this never worked."""
    item = {"topic": "בריכה", "section": "מחירים", "label": "כניסה", "price": "45", "discounted": "40"}
    text = agent_context.haystack(item)
    assert "45" in text
    assert "40" in text


def test_haystack_excludes_structural_keys():
    item = {"index": 3, "fingerprint": "* internal render", "topic": "בריכה", "text": "מידע אמיתי"}
    text = agent_context.haystack(item)
    assert "מידע אמיתי" in text
    assert "internal render" not in text
    assert "3" not in text.split()


# ---------- Coverage against the real, live data/kb.json ----------
# These are the actual failure cases Itay hit live-testing the agent panel.

_GYM_QUERIES = [
    "מה המחיר של חדר כושר",
    "תעדכן את הכלל בחדר הכושר על גיל מינימלי ל16",
    "חדכ",
    "שעות החדכ בשישי",
]

_POOL_QUERIES = [
    "כובע ים בבריכה",
    "תוסיף לכללי הבריכה שחובה כובע ים",
]


def _shortlist_topic_counts(query):
    items = agent_context.kb_items(kind=None)
    entries, _, _ = agent_context._shortlist(items, query, k=20)
    pool = sum(1 for e in entries if "בריכה" in e["topic"])
    gym = sum(1 for e in entries if "כושר" in e["topic"])
    return pool, gym


def test_gym_queries_surface_gym_items():
    for q in _GYM_QUERIES:
        pool, gym = _shortlist_topic_counts(q)
        assert gym >= 8, f"{q!r} only surfaced {gym}/20 gym items (pool={pool}) — regression in kb_item_text scoring"


def test_pool_queries_surface_pool_items():
    for q in _POOL_QUERIES:
        pool, gym = _shortlist_topic_counts(q)
        assert pool >= 8, f"{q!r} only surfaced {pool}/20 pool items (gym={gym})"


def test_gym_item_present_for_age_rule_query():
    """The exact case Itay reported: asking to change the gym minimum-age
    rule must at least surface a gym item, not exclusively pool items."""
    items = agent_context.kb_items(kind=None)
    entries, _, _ = agent_context._shortlist(
        items, "תעדכן את הכלל בחדר הכושר על גיל מינימלי ל16", k=20
    )
    assert any("כושר" in e["topic"] for e in entries[:5]), "no gym item in the top 5 for a gym age-rule request"
