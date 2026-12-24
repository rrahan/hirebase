"""CLI integration tests."""

import json
from pathlib import Path

from workday_discovery.cli import main


def test_cli_seeds_stats_and_export(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "cli.db"
    seed_file = tmp_path / "seeds.txt"
    seed_file.write_text(
        "https://acme.wd5.myworkdayjobs.com/en-US/Careers\n"
        "https://wd1.myworkdaysite.com/en-US/recruiting/avnet/External\n",
        encoding="utf-8",
    )
    out_file = tmp_path / "out.json"

    assert main(["--db", str(db_path), "seeds", "--file", str(seed_file)]) == 0
    seed_out = json.loads(capsys.readouterr().out)
    assert seed_out["files"][0]["portals_inserted"] == 2

    assert main(["--db", str(db_path), "stats"]) == 0
    stats_out = json.loads(capsys.readouterr().out)
    assert stats_out["total_portals"] == 2

    assert main(["--db", str(db_path), "export", "--out", str(out_file), "--format", "json"]) == 0
    export_out = json.loads(capsys.readouterr().out)
    assert export_out["exported"] == 2
    assert len(json.loads(out_file.read_text(encoding="utf-8"))) == 2
