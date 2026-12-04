"""Vercel build step: migrate the database and, where asked, load the demo data.

SEED_DEMO decides what happens to the demo funeral home on each deploy:

* ``0`` or unset (production): never touched.
* ``1``: created, or recreated only when DEMO_VERSION changed.
* ``reset`` (staging): recreated on every deploy, so staging always starts from the same data.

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
    seed = env.get("SEED_DEMO", "0").strip().lower()
    if seed == "reset" and env.get("VERCEL_ENV") == "production":
        print("SEED_DEMO=reset is ignored in production: it would wipe the demo home on every deploy.", flush=True)
        seed = "1"
    if seed == "reset":
        run("seed_demo", "--reset", env=env)
    elif seed == "1":
        run("seed_demo", env=env)
    else:
        print("SEED_DEMO is off: demo data left as is.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
