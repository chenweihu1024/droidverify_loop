import subprocess
from pathlib import Path

from dvl.cli import main
from dvl.git_ignore import BLOCK_BEGIN, IGNORE_PATTERNS
from dvl.init_cmd import init_project


def _git(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=project,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git(project: Path) -> None:
    _git(project, "init")
    (project / "app.txt").write_text("business\n", encoding="utf-8")
    _git(project, "add", "app.txt")
    _git(project, "-c", "user.name=tester", "-c", "user.email=tester@example.com", "commit", "-m", "seed")


def test_init_ignores_dvl_files_on_git_add(tmp_path: Path):
    _init_git(tmp_path)
    (tmp_path / ".gitignore").write_text("*.iml\n", encoding="utf-8")
    init_project(tmp_path)
    gitignore = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert "*.iml" in gitignore
    assert BLOCK_BEGIN in gitignore
    for pattern in IGNORE_PATTERNS:
        assert pattern in gitignore
    exclude = (tmp_path / ".git/info/exclude").read_text(encoding="utf-8")
    assert BLOCK_BEGIN in exclude
    (tmp_path / ".dvl/dvl-state/07_report.md").write_text("report\n", encoding="utf-8")
    (tmp_path / ".dvl/dvl-state/screenshot.png").write_bytes(b"png")
    _git(tmp_path, "add", ".")
    staged = _git(tmp_path, "diff", "--cached", "--name-only").stdout.splitlines()
    assert ".gitignore" in staged
    assert not any(path.startswith(".dvl/") for path in staged)
    assert ".run/DVL_Verify.run.xml" not in staged
    assert ".idea/runConfigurations/DVL_Verify.xml" not in staged
    status = _git(tmp_path, "status", "--porcelain").stdout
    assert ".dvl/" not in status
    assert ".run/DVL_Verify.run.xml" not in status


def test_track_git_opt_in_allows_staging(tmp_path: Path):
    _init_git(tmp_path)
    init_project(tmp_path)
    assert main(["track-git", "--project", str(tmp_path)]) == 0
    gitignore = (tmp_path / ".gitignore").read_text(encoding="utf-8") if (tmp_path / ".gitignore").exists() else ""
    assert BLOCK_BEGIN not in gitignore
    _git(tmp_path, "add", ".dvl/config.yaml")
    staged = _git(tmp_path, "diff", "--cached", "--name-only").stdout.splitlines()
    assert ".dvl/config.yaml" in staged
    assert main(["untrack-git", "--project", str(tmp_path)]) == 0
    _git(tmp_path, "reset")
    _git(tmp_path, "add", ".")
    staged_again = _git(tmp_path, "diff", "--cached", "--name-only").stdout.splitlines()
    assert ".dvl/config.yaml" not in staged_again


def test_init_without_git_still_writes_gitignore(tmp_path: Path):
    init_project(tmp_path)
    text = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ".dvl/" in text
    assert not (tmp_path / ".git").exists()
