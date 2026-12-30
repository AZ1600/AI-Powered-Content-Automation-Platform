#!/usr/bin/env python3
"""Create a same-day plan containing only future Europe/London posting slots."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-file", required=True)
    parser.add_argument("--output-file")
    args = parser.parse_args()

    plan_path = Path(args.plan_file)
    plan = json.loads(plan_path.read_text())
    today = datetime.now(ZoneInfo("Europe/London"))
    if plan.get("plan_date") != today.date().isoformat():
        raise SystemExit("Plan date is not today; refusing to create a catch-up queue.")

    now_slot = today.strftime("%H:%M")
    for account in ("account1", "account2"):
        payload = plan.get("accounts", {}).get(account, {})
        payload["posts"] = [post for post in payload.get("posts", []) if str(post.get("slot", "")) > now_slot]

    output_path = Path(args.output_file) if args.output_file else plan_path.with_name(
        f"{plan_path.stem}-remaining{plan_path.suffix}"
    )
    output_path.write_text(json.dumps(plan, indent=2) + "\n")
    counts = {account: len(plan["accounts"].get(account, {}).get("posts", [])) for account in ("account1", "account2")}
    print(json.dumps({"output_file": str(output_path), "current_slot": now_slot, "remaining_posts": counts}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
