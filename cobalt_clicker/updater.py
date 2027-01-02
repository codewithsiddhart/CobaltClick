"""GitHub update checker, changelog fetcher, and safe self-updater for CobaltClick."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__


GITHUB_REPO = "codewithsiddhart/CobaltClick"
BRANCH = "main"
RAW_BASE = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{BRANCH}"
COMMITS_API = f"https://api.github.com/repos/{GITHUB_REPO}/commits?sha={BRANCH}&per_page=8"
TARBALL_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/{BRANCH}.tar.gz"


def _parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v)
    return tuple(int(n) for n in nums) if nums else (0,)


def _http_get_text(url: str, timeout: float = 5.0) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"CobaltClick/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


@dataclass
class UpdateCheckResult:
    ok: bool = True
    current_version: str = __version__
    remote_version: str = __version__
    update_available: bool = False
    install_mode: str = "user"  # "git", "user", "system"
    changelog: str = ""
    commits: list[tuple[str, str, str]] = field(default_factory=list)  # (sha7, date, message)
    error: str = ""


class CobaltUpdater:
    """Checks GitHub for newer CobaltClick versions/commits and performs 1-click updates."""

    def __init__(self) -> None:
        self.app_root = Path(__file__).resolve().parent.parent

    def detect_install_mode(self) -> str:
        if (self.app_root / ".git").exists() and shutil.which("git"):
            return "git"
        if str(self.app_root).startswith("/usr/"):
            return "system"
        return "user"

    def local_changelog(self) -> str:
        p = self.app_root / "CHANGELOG.md"
        if p.exists():
            try:
                return p.read_text(encoding="utf-8")
            except OSError:
                pass
        return f"# CobaltClick v{__version__}\n\nNo local changelog found."

    def _local_git_sha(self) -> str:
        if not (self.app_root / ".git").exists() or not shutil.which("git"):
            return ""
        try:
            res = subprocess.run(
                ["git", "-C", str(self.app_root), "rev-parse", "--short=7", "HEAD"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            if res.returncode == 0:
                return res.stdout.strip()
        except Exception:
            pass
        return ""

    def check(self) -> UpdateCheckResult:
        mode = self.detect_install_mode()
        res = UpdateCheckResult(
            current_version=__version__,
            remote_version=__version__,
            install_mode=mode,
            changelog=self.local_changelog(),
        )
        try:
            init_txt = _http_get_text(f"{RAW_BASE}/cobalt_clicker/__init__.py", timeout=5.0)
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_txt)
            if m:
                res.remote_version = m.group(1)
        except Exception as exc:
            res.ok = False
            res.error = f"Could not reach GitHub ({exc})"
            return res

        # Fetch remote changelog if available
        try:
            cl = _http_get_text(f"{RAW_BASE}/CHANGELOG.md", timeout=5.0)
            if cl.strip():
                res.changelog = cl
        except Exception:
            pass

        # Fetch recent commits
        latest_sha = ""
        try:
            raw_json = _http_get_text(COMMITS_API, timeout=5.0)
            items = json.loads(raw_json)
            for item in items[:8]:
                sha = str(item.get("sha", ""))[:7]
                commit = item.get("commit", {})
                msg = str(commit.get("message", "")).splitlines()[0]
                date = str(commit.get("author", {}).get("date", ""))[:10]
                res.commits.append((sha, date, msg))
            if res.commits:
                latest_sha = res.commits[0][0]
        except Exception:
            pass

        version_newer = _parse_version(res.remote_version) > _parse_version(__version__)
        local_sha = self._local_git_sha()
        commit_newer = bool(local_sha and latest_sha and local_sha != latest_sha)
        res.update_available = version_newer or commit_newer
        return res

    def perform_update(self) -> tuple[bool, str]:
        """Updates CobaltClick in place. Returns (success, message)."""
        mode = self.detect_install_mode()

        if mode == "system":
            return (
                False,
                "Installed as a system Arch package (/usr/lib). Update via: cd CobaltClick && git pull && makepkg -si",
            )

        if mode == "git":
            try:
                r = subprocess.run(
                    ["git", "-C", str(self.app_root), "pull", "--ff-only", "origin", BRANCH],
                    capture_output=True,
                    text=True,
                    timeout=30.0,
                )
                if r.returncode == 0:
                    out = (r.stdout or "").strip() or "Updated cleanly via git."
                    return True, out
                return False, f"git pull failed: {(r.stderr or r.stdout).strip()}"
            except Exception as exc:
                return False, f"git update error: {exc}"

        # User install (~/.local/share/cobalt-clicker): download latest tarball and replace code files safely
        tmp_dir = Path(tempfile.mkdtemp(prefix="cobalt-update-"))
        try:
            tar_path = tmp_dir / "latest.tar.gz"
            req = urllib.request.Request(TARBALL_URL, headers={"User-Agent": f"CobaltClick/{__version__}"})
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                tar_path.write_bytes(resp.read())

            extract_dir = tmp_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            with tarfile.open(tar_path, "r:gz") as tf:
                tf.extractall(extract_dir, filter="data")

            roots = [p for p in extract_dir.iterdir() if p.is_dir()]
            if not roots:
                return False, "Downloaded archive was empty."
            src_root = roots[0]

            # Update python package, assets, main.py, and CHANGELOG.md (user config in ~/.config is untouched!)
            for folder in ("cobalt_clicker", "assets"):
                src_f = src_root / folder
                dst_f = self.app_root / folder
                if src_f.exists():
                    if dst_f.exists():
                        shutil.rmtree(dst_f)
                    shutil.copytree(src_f, dst_f)

            for fname in ("main.py", "CHANGELOG.md"):
                src_file = src_root / fname
                if src_file.exists():
                    shutil.copy2(src_file, self.app_root / fname)
            os.chmod(self.app_root / "main.py", 0o755)

            # Refresh local icon if present
            icon_src = self.app_root / "assets" / "dev.cobaltclick.app.png"
            if icon_src.exists():
                icon_dir = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "icons/hicolor/256x256/apps"
                icon_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(icon_src, icon_dir / "dev.cobaltclick.app.png")
                shutil.copy2(icon_src, icon_dir / "cobalt-clicker.png")

            return True, "Updated to the latest version! Click 'Restart App' to apply."
        except Exception as exc:
            return False, f"Update failed: {exc}"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
