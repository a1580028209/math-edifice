#!/usr/bin/env python3
"""Create the public GitHub repository for math-edifice.

Reads the token from the OS credential helper (git credential fill) so no
secret is ever passed on the command line or written to disk.
"""
import json
import subprocess
import sys
import urllib.error
import urllib.request

REPO_NAME = sys.argv[1] if len(sys.argv) > 1 else "math-edifice"
DESCRIPTION = ("A machine-checked mathematics corpus index and theory edifice: "
               "24,223 Lean-4 formalisations (DeepMind Formal Papers) + 736 "
               "AI-authored manuscripts in 376 result families (OpenAI openai/math).")


def get_token():
    inp = "protocol=https\nhost=github.com\n\n"
    res = subprocess.run(["git", "credential", "fill"], input=inp,
                         capture_output=True, text=True, errors="replace")
    if res.returncode != 0:
        raise SystemExit("git credential fill failed")
    for line in res.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no password in credential helper output")


def api(tok, path, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"https://api.github.com{path}", data=data,
                                 method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "math-edifice-setup")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
        return resp.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:400]


def main():
    tok = get_token()
    status, user = api(tok, "/user")
    if status != 200:
        raise SystemExit(f"auth failed: {user}")
    owner = user["login"]
    print(f"owner = {owner}")

    status, repo = api(tok, f"/repos/{owner}/{REPO_NAME}")
    if status == 200:
        print(f"repo already exists: {repo['html_url']} "
              f"(private={repo['private']})")
    else:
        status, repo = api(tok, "/user/repos", "POST", {
            "name": REPO_NAME,
            "description": DESCRIPTION,
            "private": False,
            "auto_init": False,
            "has_issues": True,
            "has_wiki": False,
            "topics": ["mathematics", "lean4", "formalization",
                       "theorem-proving", "corpus", "index"],
        })
        if status not in (200, 201):
            raise SystemExit(f"create failed: {status} {repo}")
        print(f"created public repo: {repo['html_url']}")
    print(f"clone url: {repo['clone_url']}")


if __name__ == "__main__":
    main()
