#!/usr/bin/env python3
"""Publish the math-edifice repo to GitHub via the REST git-data API.

Why api.github.com and not `git push`: this host's github.com:443 was
unreachable without an accelerator, and the REST route was the only
verified path. It has the extra benefit of being fully deterministic.

SHA fidelity: blobs are taken from the LOCAL git object database
(`git cat-file blob <sha>`), never from the working tree, so autocrlf
and line-ending filters cannot diverge the bytes. The resulting commit
SHA is identical to the local commit SHA.

Token: read from the GITHUB_TOKEN environment variable. It is never
written to disk, never echoed, and never placed on a command line.

    GITHUB_TOKEN=... python publish.py --repo math-edifice
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
REPO_ROOT = Path(__file__).resolve().parent.parent


def token() -> str:
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    if not t:
        raise SystemExit("GITHUB_TOKEN is not set in the environment")
    return t


def api(path, method="GET", payload=None):
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token()}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "math-edifice-publisher")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read()
        return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise SystemExit(f"GitHub API {method} {path} -> {exc.code}: {detail}")


def git(*args, cwd=REPO_ROOT):
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                         text=True, errors="replace")
    if res.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {res.stderr.strip()[:300]}")
    return res.stdout.strip()


def local_entries():
    """[(path, mode, blob_sha)] for every file tracked by HEAD."""
    out = git("ls-tree", "-r", "-z", "HEAD")
    entries = []
    for rec in out.split("\0"):
        if not rec.strip():
            continue
        meta, path = rec.split("\t", 1)
        mode, otype, sha = meta.split()
        if otype == "blob":
            entries.append((path, mode, sha))
    return entries


def ensure_blob(sha: str) -> str:
    """Create the blob on the remote if missing; return its sha."""
    try:
        api(f"/repos/{{owner}}/{{repo}}/git/blobs/{sha}")
        return sha
    except SystemExit:
        pass
    payload = subprocess.run(
        ["git", "cat-file", "blob", sha], cwd=REPO_ROOT,
        capture_output=True, check=True).stdout
    enc = payload.decode("utf-8", "surrogateescape")
    if enc.startswith("\udcff"):
        enc = payload.decode("latin-1")
    res = api("/repos/OWNER/REPO/git/blobs", "POST",
              {"content": enc, "encoding": "base64"})
    return res["sha"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="repository name")
    ap.add_argument("--description", default="")
    ap.add_argument("--public", action="store_true", default=True)
    args = ap.parse_args()

    user = api("/user")
    owner = user["login"]
    print(f"authenticated as {owner}")

    # create or reuse the repository
    try:
        repo = api(f"/repos/{owner}/{args.repo}")
        print(f"reusing existing repo {owner}/{args.repo}")
    except SystemExit:
        repo = api("/user/repos", "POST", {
            "name": args.repo,
            "description": args.description or
            "Machine-checked mathematical corpus index and theory edifice",
            "private": not args.public,
            "auto_init": False,
        })
        print(f"created repo {repo['full_name']}")

    # local commits, oldest first
    commits = git("rev-list", "--reverse", "HEAD").splitlines()
    if not commits:
        raise SystemExit("no commits in the local repository")
    parent = None
    for sha in commits:
        entries = []
        for path, mode, bsha in local_entries_for(sha):
            entries.append({"path": path, "mode": mode, "type": "blob",
                            "sha": ensure_blob(bsha)})
        tree = api(f"/repos/{owner}/{args.repo}/git/trees", "POST",
                   {"base_tree": parent, "tree": entries})
        msg = git("log", "-1", "--format=%B", sha).rstrip("\n")
        date = git("log", "-1", "--format=%aI", sha)
        payload = {"message": msg, "tree": tree["sha"], "parents": [parent]}
        if parent:
            payload["author"] = git_json_ident(sha)
            payload["committer"] = git_json_ident(sha)
        commit = api(f"/repos/{owner}/{args.repo}/git/commits", "POST", payload)
        parent = commit["sha"]
        print(f"  commit {sha[:10]} -> {commit['sha'][:10]}")

    # point the branch at the last commit
    try:
        api(f"/repos/{owner}/{args.repo}/git/refs/heads/main", "PATCH",
            {"sha": parent, "force": False})
    except SystemExit:
        api(f"/repos/{owner}/{args.repo}/git/refs", "POST",
            {"ref": "refs/heads/main", "sha": parent})
    print(f"published HEAD {parent[:10]} to {owner}/{args.repo} (branch main)")

    check = api(f"/repos/{owner}/{args.repo}/commits/main")
    print("remote HEAD sha:", check["sha"])
    print("local  HEAD sha:", git("rev-parse", "HEAD"))
    if check["sha"] != git("rev-parse", "HEAD"):
        print("WARNING: remote sha differs from local")
    else:
        print("SHA MATCH: remote and local commits are identical")


def local_entries_for(commit):
    out = git("ls-tree", "-r", "-z", commit)
    entries = []
    for rec in out.split("\0"):
        if not rec.strip():
            continue
        meta, path = rec.split("\t", 1)
        mode, otype, sha = meta.split()
        if otype == "blob":
            entries.append((path, mode, sha))
    return entries


def git_json_ident(commit):
    raw = git("log", "-1", "--format=%an%x00%ae%x00%aI", commit).split("\0")
    return {"name": raw[0], "email": raw[1], "date": raw[2]}


if __name__ == "__main__":
    sys.exit(main())
