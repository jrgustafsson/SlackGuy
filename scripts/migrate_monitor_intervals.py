"""One-off migration: update monitor check intervals from 3h to 24h.

Usage:
    python -m scripts.migrate_monitor_intervals [--dry-run]

Run from the project root with the same .env as the bot.
"""

import asyncio
import json
import sys

from src.db.database import async_session, init_db
from src.db.models import BotConfig

OLD_INTERVAL = 3
NEW_INTERVAL = 24
PREFIX = "monitor_feed:"


async def migrate(dry_run: bool = False):
    await init_db()

    async with async_session() as session:
        from sqlalchemy import select

        stmt = select(BotConfig).where(BotConfig.key.like(f"{PREFIX}%"))
        result = await session.execute(stmt)
        rows = result.scalars().all()

        updated = 0
        for row in rows:
            try:
                data = json.loads(row.value)
            except json.JSONDecodeError:
                print(f"  SKIP {row.key} (invalid JSON)")
                continue

            current = data.get("check_interval_hours")
            name = data.get("name", row.key)

            if current == OLD_INTERVAL:
                if dry_run:
                    print(f"  WOULD UPDATE {name}: {OLD_INTERVAL}h -> {NEW_INTERVAL}h")
                else:
                    data["check_interval_hours"] = NEW_INTERVAL
                    row.value = json.dumps(data)
                    print(f"  UPDATED {name}: {OLD_INTERVAL}h -> {NEW_INTERVAL}h")
                updated += 1
            else:
                print(f"  SKIP {name}: currently {current}h")

        if not dry_run and updated:
            await session.commit()

        label = "would update" if dry_run else "updated"
        print(f"\nDone. {updated} monitor(s) {label}, {len(rows) - updated} unchanged.")


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    if dry_run:
        print("DRY RUN — no changes will be written\n")
    asyncio.run(migrate(dry_run))
