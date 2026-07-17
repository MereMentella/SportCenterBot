"""
run_tests.py — Automated scenario tester for the Sport Center bot.
Runs every scenario in test_bot_scenarios.txt and prints pass/fail results.
"""

import json
import os
import sys
import time
from dotenv import load_dotenv
load_dotenv()

import bot_core

SCENARIOS_FILE = "test_bot_scenarios.txt"
RATE_LIMIT_DELAY = 3.0   # seconds between API calls — Groq/Cerebras allow far more
                         # than Gemini free tier's 10 req/min this was originally tuned for
MAX_RETRIES = 3           # retries on 429 rate-limit errors


def call_with_retry(fn):
    """Call fn(), retrying up to MAX_RETRIES times on 429 rate-limit errors."""
    for attempt in range(MAX_RETRIES):
        try:
            return fn()
        except Exception as e:
            msg = str(e)
            if "429" in msg or "quota" in msg.lower():
                # Extract suggested retry delay from the error message if present
                import re
                match = re.search(r"retry in (\d+)", msg)
                wait = int(match.group(1)) + 2 if match else 60 * (attempt + 1)
                print(f"\n        [rate-limit] waiting {wait}s before retry {attempt + 1}/{MAX_RETRIES}...", end="")
                time.sleep(wait)
            else:
                raise
    raise RuntimeError(f"Still rate-limited after {MAX_RETRIES} retries")


def judge_response(bot_reply, criterion):
    """Ask the judge model whether the bot response meets the criterion. Returns (pass: bool, reason: str)."""
    prompt = f"""You are a strict QA evaluator for a chatbot.

Criterion: {criterion}

Bot reply:
\"\"\"
{bot_reply}
\"\"\"

Answer in JSON only, with two fields:
- "pass": true if the bot reply fully satisfies the criterion, false otherwise.
- "reason": one short sentence explaining your verdict.

JSON:"""
    try:
        # Route the judge through the provider fallback chain too, so a single
        # exhausted provider (e.g. Gemini's 20/day) doesn't sink every
        # judge-scored scenario.
        text = bot_core.judge_json(prompt).strip()
        # Strip markdown code fences if present
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        data = json.loads(text.strip())
        return bool(data.get("pass")), str(data.get("reason", ""))
    except Exception as e:
        return False, f"Judge error: {e}"


def run_scenario(bot_model, scenario):
    """Run a single scenario. Returns dict with result info."""
    chat = bot_model.start_chat()
    messages = scenario["messages"]
    bot_reply = ""
    resolved = None
    is_complaint = None

    for msg in messages:
        time.sleep(RATE_LIMIT_DELAY)
        try:
            # No call_with_retry here: chat.send_message() already tries every
            # configured provider (Groq -> Cerebras -> Gemini) per call, so a
            # failure here means all of them failed this turn. Retrying the
            # whole chain 3x with up to 60s backoff each just burns minutes
            # without fixing a malformed-JSON response from one provider.
            response = chat.send_message(msg)
            parsed = bot_core.parse_reply(response.text)
            bot_reply = parsed.reply
            resolved = parsed.resolved
            is_complaint = parsed.is_complaint
        except Exception as e:
            return {
                "name": scenario["name"],
                "category": scenario["category"],
                "passed": False,
                "reason": f"API error: {e}",
                "bot_reply": "",
            }

    check_type = scenario.get("check_type", "keyword")
    check_contains = scenario.get("check_contains", [])
    check_not_contains = scenario.get("check_not_contains", [])
    criterion = scenario.get("judge_criterion", "")
    expected_resolved = scenario.get("check_resolved")
    expected_is_complaint = scenario.get("check_is_complaint")

    passed = True
    reason = "OK"

    # Structured-field checks (escalation logic)
    if expected_resolved is not None and resolved != expected_resolved:
        passed = False
        reason = f"Expected resolved={expected_resolved}, got {resolved}"
    if passed and expected_is_complaint is not None and is_complaint != expected_is_complaint:
        passed = False
        reason = f"Expected is_complaint={expected_is_complaint}, got {is_complaint}"

    # Keyword checks
    if passed and check_type in ("keyword", "both"):
        for kw in check_contains:
            if kw not in bot_reply:
                passed = False
                reason = f"Missing expected keyword: '{kw}'"
                break
        if passed:
            for kw in check_not_contains:
                if kw in bot_reply:
                    passed = False
                    reason = f"Found forbidden keyword: '{kw}'"
                    break

    # Judge checks
    if passed and check_type in ("judge", "both") and criterion:
        time.sleep(RATE_LIMIT_DELAY)  # still pace judge calls
        judge_passed, judge_reason = judge_response(bot_reply, criterion)
        if not judge_passed:
            passed = False
            reason = f"Judge: {judge_reason}"
        elif check_type == "judge":
            reason = f"Judge: {judge_reason}"

    return {
        "name": scenario["name"],
        "category": scenario["category"],
        "passed": passed,
        "reason": reason,
        "bot_reply": bot_reply,
    }


def main():
    try:
        bot_core.configure_providers()  # both the bot and the judge run the fallback chain
    except RuntimeError as e:
        print(f"Error: {e}")
        sys.exit(1)

    print("Building bot model...")
    try:
        bot_model = bot_core.build_model()
    except Exception as e:
        print(f"Failed to build bot model: {e}")
        sys.exit(1)

    with open(SCENARIOS_FILE, "r", encoding="utf-8") as f:
        scenarios = json.load(f)

    print(f"Running {len(scenarios)} scenarios...\n")

    results = []
    current_category = None

    for i, scenario in enumerate(scenarios, 1):
        if scenario["category"] != current_category:
            current_category = scenario["category"]
            print(f"\n{'='*60}")
            print(f"  {current_category}")
            print(f"{'='*60}")

        sys.stdout.write(f"  [{i:02d}] {scenario['name']} ... ")
        sys.stdout.flush()

        result = run_scenario(bot_model, scenario)
        results.append(result)

        status = "✅ PASS" if result["passed"] else "❌ FAIL"
        print(status)
        if not result["passed"]:
            print(f"        Reason: {result['reason']}")
            # Show a short excerpt of the bot reply on failure
            excerpt = result["bot_reply"][:200].replace("\n", " ")
            print(f"        Reply:  {excerpt}...")

    # Summary
    passed = sum(1 for r in results if r["passed"])
    total = len(results)
    failed = total - passed

    print(f"\n{'='*60}")
    print(f"  RESULTS: {passed}/{total} passed  ({failed} failed)")
    print(f"{'='*60}")

    if failed:
        print("\nFailed scenarios:")
        for r in results:
            if not r["passed"]:
                print(f"  ❌ {r['name']}")
                print(f"     {r['reason']}")


if __name__ == "__main__":
    main()
