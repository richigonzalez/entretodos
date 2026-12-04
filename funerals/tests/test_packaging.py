"""Guards for deployment metadata."""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _name(requirement: str) -> str:
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_every_dependency_is_pinned_in_uv_lock():
    """Vercel and CI install from uv.lock; CI also runs `uv lock --check`."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    locked = {package["name"] for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    wanted = pyproject["project"]["dependencies"] + pyproject["dependency-groups"]["dev"]
    assert {_name(r) for r in wanted} <= locked


def test_vercel_deploys_only_main_and_develop():
    git = json.loads((ROOT / "vercel.json").read_text())["git"]["deploymentEnabled"]
    assert git == {"**": False, "main": True, "develop": True}


def test_vercel_cron_points_to_existing_route():
    from django.urls import resolve

    config = json.loads((ROOT / "vercel.json").read_text())
    for cron in config["crons"]:
        assert resolve(cron["path"]).url_name == "cron_reconcile"
