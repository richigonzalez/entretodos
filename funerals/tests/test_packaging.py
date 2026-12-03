"""Guards for deployment metadata."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_pyproject_dependencies_match_requirements():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    requirements = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    assert sorted(pyproject["project"]["dependencies"]) == sorted(requirements)


def test_vercel_cron_points_to_existing_route():
    from django.urls import resolve

    config = json.loads((ROOT / "vercel.json").read_text())
    for cron in config["crons"]:
        assert resolve(cron["path"]).url_name == "cron_reconcile"
