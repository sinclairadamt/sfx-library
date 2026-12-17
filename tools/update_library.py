#!/usr/bin/env python3
"""
update_library.py — regenerate data.json and publish it to GitHub.

Desktop-launcher entry point for the "Update Library" action: runs the same
scan/classify logic as build_index.py against the local SFX Libraries folder,
then commits and pushes data.json to the sfx-library repo if it changed.
Reports the outcome in a native macOS dialog.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

TOOLS_DIR = Path(__file__).parent
REPO_DIR = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))

from build_index import iter_audio_files, build_entry  # noqa: E402
from mac_ui import show_popup  # noqa: E402

LOCAL_SFX_DIR = Path.home() / "Library/CloudStorage/OneDrive-SinclairCommunityCollege/Sinclair/SFX Libraries"
DATA_JSON = REPO_DIR / "data.json"
WORKERS = 8

# GitHub accounts: the repo is pushed as PUSH_ACCOUNT, then gh is switched
# back to DEFAULT_ACCOUNT. Both must be logged in via `gh auth login`.
PUSH_ACCOUNT = "sinclairadamt"
DEFAULT_ACCOUNT = "adamjthompson"

# Apps launched from Finder get a minimal PATH, so look for gh explicitly.
GH_BIN = (
    shutil.which('gh')
    or next((p for p in ('/opt/homebrew/bin/gh', '/usr/local/bin/gh') if Path(p).exists()), None)
)


def run_git(*args):
    return subprocess.run(
        ['git', *args], cwd=REPO_DIR, check=True,
        capture_output=True, text=True,
        env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'},
    )


def gh_switch(user):
    subprocess.run(
        [GH_BIN, 'auth', 'switch', '--hostname', 'github.com', '--user', user],
        check=True, capture_output=True, text=True,
    )


def unpushed_commit_count():
    """Commits on local main not yet on origin/main (e.g. from a failed push)."""
    try:
        return int(run_git('rev-list', '--count', 'origin/main..HEAD').stdout.strip())
    except (subprocess.CalledProcessError, ValueError):
        return 0


def push_to_github(commit=True):
    """Commit data.json (if commit) and push it as PUSH_ACCOUNT, always
    switching gh back to DEFAULT_ACCOUNT afterward."""
    if not GH_BIN:
        raise RuntimeError("GitHub CLI (gh) not found. Install it with: brew install gh")

    try:
        gh_switch(PUSH_ACCOUNT)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f"Could not switch GitHub account to {PUSH_ACCOUNT}:\n{e.stderr or e.stdout}\n"
            f"Log in once in Terminal with: gh auth login"
        )

    try:
        if commit:
            run_git('add', 'data.json')
            run_git('commit', '-m', 'Automated library update via update_library.py')
        # Use gh (now on PUSH_ACCOUNT) as the credential helper for this push only.
        run_git(
            '-c', 'credential.helper=',
            '-c', f'credential.helper=!"{GH_BIN}" auth git-credential',
            'push', 'origin', 'main',
        )
    finally:
        try:
            gh_switch(DEFAULT_ACCOUNT)
        except subprocess.CalledProcessError as e:
            print(f"Warning: could not switch gh back to {DEFAULT_ACCOUNT}: {e.stderr}", file=sys.stderr)


def scan_library():
    files = list(iter_audio_files(LOCAL_SFX_DIR))

    entries = []
    errors = []
    with ThreadPoolExecutor(max_workers=WORKERS) as executor:
        future_map = {executor.submit(build_entry, f, LOCAL_SFX_DIR): f for f in files}
        for fut in as_completed(future_map):
            try:
                entries.append(fut.result())
            except Exception as e:
                errors.append((str(future_map[fut]), str(e)))

    entries.sort(key=lambda e: (
        e.get('src', '').lower(),
        e.get('pk', '').lower(),
        e.get('n', '').lower(),
    ))
    return entries, errors


def main():
    if not LOCAL_SFX_DIR.is_dir():
        show_popup("Library Update Error", f"Directory not found!\nCheck path:\n{LOCAL_SFX_DIR}")
        sys.exit(1)

    old_count = 0
    if DATA_JSON.exists():
        try:
            old_count = len(json.loads(DATA_JSON.read_text(encoding='utf-8')))
        except Exception:
            pass

    entries, errors = scan_library()

    DATA_JSON.write_text(
        json.dumps(entries, separators=(',', ':'), ensure_ascii=False),
        encoding='utf-8',
    )

    status = run_git('status', '--porcelain', '--', 'data.json')
    data_changed = bool(status.stdout.strip())
    if not data_changed and unpushed_commit_count() == 0:
        show_popup(
            "Sinclair Sound Library",
            f"Scan complete!\n\nTotal Library Size: {len(entries)} sounds\nNo changes detected. Skipping GitHub push.",
        )
        return

    message = f"Update Complete!\n\nTotal Library Size: {len(entries)} sounds\n"
    delta = len(entries) - old_count
    if delta > 0:
        message += f"New files added: {delta}\n"
    elif delta < 0:
        message += f"Files removed: {-delta}\n"

    try:
        push_to_github(commit=data_changed)
        message += f"\nSuccessfully pushed to GitHub as {PUSH_ACCOUNT}!"
    except subprocess.CalledProcessError as e:
        message += f"\nGitHub push failed:\n{e.stderr or e.stdout}"
    except RuntimeError as e:
        message += f"\nGitHub push failed:\n{e}"

    if errors:
        message += f"\n\n{len(errors)} file(s) failed to process (see terminal log)."
        for path, msg in errors[:10]:
            print(f"  {path}: {msg}", file=sys.stderr)

    show_popup("Sinclair Sound Library", message)


if __name__ == '__main__':
    main()
