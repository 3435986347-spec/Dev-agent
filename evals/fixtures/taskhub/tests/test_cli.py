import subprocess
import sys


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "taskhub", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_add_and_stats() -> None:
    result = _run("add", "写周报")
    assert result.returncode == 0
    assert "写周报" in result.stdout


def test_unknown_subcommand_exits_nonzero() -> None:
    assert _run("nope").returncode != 0
