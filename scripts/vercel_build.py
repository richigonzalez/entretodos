"""Vercel build step: migrate the database and load the demo data.

Vercel runs collectstatic on its own. If no database is attached yet, the build still
succeeds and prints what is missing, so the first deploy does not block on infrastructure.
"""

from __future__ import annotations

import os
import subprocess
import sys


def run(*args: str, env: dict[str, str]) -> None:
    print("$ python manage.py " + " ".join(args), flush=True)
    subprocess.run([sys.executable, "manage.py", *args], check=True, env=env)  # noqa: S603


def main() -> int:
    env = dict(os.environ)
    # Prefer the direct (non-pooled) Neon endpoint for DDL.
    direct = env.get("DATABASE_URL_UNPOOLED") or env.get("POSTGRES_URL_NON_POOLING")
    if direct:
        env["DATABASE_URL"] = direct
    if not (env.get("DATABASE_URL") or env.get("POSTGRES_URL")):
        print("WARNING: no DATABASE_URL. Connect Postgres (Neon) to the Vercel project and redeploy.", flush=True)
        return 0
    run("migrate", "--noinput", env=env)
    run("createcachetable", env=env)
    if env.get("SEED_DEMO", "1") == "1":
        run("seed_demo", env=env)
    return 0


if __name__ == "__main__":
    sys.exit(main())
