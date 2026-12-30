"""Check GitHub Actions push badges against the latest commit on each branch."""

import argparse
from dataclasses import dataclass, replace
from html import unescape
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


IMAGE = re.compile(
    r"(?P<link>\[)?!\[[^\]\n]*\]\((?P<source>https://github\.com/"
    r"[^\s)]+/actions/workflows/[^\s)]+/badge\.svg[^\s)]*)\)"
    r"(?(link)\]\((?P<target>[^\s)]+)\))"
)
WORKFLOW = re.compile(
    r"https://github\.com/([a-zA-Z0-9-]+/(?!\.{1,2}/)[a-zA-Z0-9_.-]+)"
    r"/actions/workflows/([a-zA-Z0-9_.-]+\.ya?ml)"
)
BRANCH = re.compile(r"(?!.*\.\.)(?!\.)(?!.*\/\.)[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*")
SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class Badge:
    repo: str
    filename: str
    branch: str


@dataclass(frozen=True)
class Result:
    badge: Badge
    state: str
    note: str
    head: str = ""
    run: int | None = None


def parse_badge(image, fallback):
    source, _, query = unescape(image["source"]).partition("?")
    workflow = source.removesuffix("/badge.svg")
    match = WORKFLOW.fullmatch(workflow)
    if not match or source != workflow + "/badge.svg":
        raise ValueError("use a GitHub workflow file name ending in .yml or .yaml")
    if image["target"] and image["target"].partition("?")[0] != workflow:
        raise ValueError("the badge and its link point to different workflows")
    pairs = parse_qsl(query, keep_blank_values=True, max_num_fields=4)
    filters = dict(pairs)
    if len(filters) != len(pairs) or filters.keys() - {"branch", "event"}:
        raise ValueError("use at most one branch filter and one event filter")
    if filters.get("event", "push") != "push":
        raise ValueError("only push badges are supported")
    branch = filters.get("branch", fallback)
    if ("branch" in filters or branch) and not BRANCH.fullmatch(branch):
        raise ValueError("unsupported branch name")
    return Badge(*match.groups(), branch)


def discover(markdown, fallback=""):
    """Read inline Markdown images, ignoring fenced examples and inline code."""
    badges = {}
    fence = None
    for number, line in enumerate(markdown.splitlines(), start=1):
        block = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence:
            if block and block[1].startswith(fence) and not line[block.end():].strip():
                fence = None
            continue
        if block:
            fence = block[1]
            continue
        line = re.sub(r"`[^`]*`", "", line)
        for image in IMAGE.finditer(line):
            try:
                badges[parse_badge(image, fallback)] = None
            except ValueError as exc:
                raise ValueError(f"line {number}: {exc}") from exc
    if not badges:
        raise ValueError("no inline GitHub Actions badges found in this file")
    return list(badges)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def github(path):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "workflow-badge-check",
    }
    if token := os.getenv("BADGE_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request("https://api.github.com/" + path, headers=headers)
    with build_opener(NoRedirect).open(request, timeout=12) as response:
        return json.load(response)


def assess(badge, head, runs):
    """Check the latest push. An older success cannot clear a pending check."""
    if not isinstance(runs, list):
        raise ValueError("invalid run list")
    if not runs:
        return Result(badge, "missing", "No push run. Check the workflow triggers.", head)
    run = runs[0]
    if (run["path"] != ".github/workflows/" + badge.filename
            or run["head_branch"] != badge.branch or run["event"] != "push"
            or not SHA.fullmatch(run["head_sha"]) or type(run["id"]) is not int):
        raise ValueError("unexpected workflow run")
    if run["head_sha"] != head:
        state, note = "stale", f'Latest push run is for `{run["head_sha"][:8]}`.'
    elif run["status"] in {"queued", "requested", "waiting", "pending", "in_progress"}:
        state, note = "pending", "Wait for the current run to finish."
    elif run["status"] != "completed":
        raise ValueError("unknown run status")
    elif run["conclusion"] == "success":
        state, note = "verified", "Push passed on this commit."
    else:
        state = run["conclusion"]
        if state not in {"failure", "cancelled", "skipped", "timed_out", "action_required",
                         "neutral", "startup_failure", "stale"}:
            raise ValueError("unknown run conclusion")
        if state == "stale":
            state = "expired"
        note = "Inspect the run before relying on this badge."
    return Result(badge, state, note, head, run["id"])


def check(badges, fetch=github):
    """Sample each branch once and query the latest run of each named workflow."""
    defaults, heads, results = {}, {}, {}
    for badge in badges:
        repo = badge.repo
        head = ""
        try:
            if repo not in defaults and (not badge.branch or os.getenv("BADGE_TOKEN")):
                project = fetch(f"repos/{repo}")
                if project["private"] is not False:
                    raise ValueError("private repository")
                defaults[repo] = project["default_branch"]
            if not badge.branch:
                if not BRANCH.fullmatch(defaults[repo]):
                    raise ValueError("unexpected default branch")
                badge = replace(badge, branch=defaults[repo])
            if badge in results:
                continue
            key = (repo, badge.branch)
            if key not in heads:
                data = fetch(f"repos/{repo}/branches/{quote(badge.branch, safe='')}")
                sha = data["commit"]["sha"]
                if not SHA.fullmatch(sha):
                    raise ValueError("invalid head SHA")
                heads[key] = sha
            head = heads[key]
            query = urlencode({"branch": badge.branch, "event": "push", "per_page": 1})
            data = fetch(f"repos/{repo}/actions/workflows/{badge.filename}/runs?{query}")
            result = assess(badge, head, data["workflow_runs"])
        except HTTPError as exc:
            tip = ("Check access or the rate limit." if exc.code in (403, 429)
                   else "Check the repository, branch and workflow path.")
            result = Result(badge, "unavailable", f"HTTP {exc.code}. {tip}", head)
        except (OSError, HTTPException, KeyError, TypeError, ValueError):
            result = Result(badge, "unavailable", "No usable public API response. Check access and retry.", head)
        results[badge] = result
    return list(results.values())


def report(results):
    states = [r.state for r in results]
    total, verified = len(states), states.count("verified")
    outputs = {"total": total, "verified": verified, "stale": states.count("stale"),
               "pending": states.count("pending"), "all-verified": str(verified == total).lower()}
    lines = [
        f"### Workflow Badge Check · {verified}/{total} verified", "",
        "| Workflow | Branch | Head | Result | Run | Evidence |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for result in results:
        b = result.badge
        url = f"https://github.com/{b.repo}"
        name = f"[`{b.repo}/{b.filename}`]({url}/actions/workflows/{b.filename})"
        head = f"[`{result.head[:8]}`]({url}/commit/{result.head})" if result.head else "—"
        run = f"[{result.run}]({url}/actions/runs/{result.run})" if result.run else "—"
        lines.append(f"| {name} | `{b.branch or 'default'}` | {head} | "
                     f"**{result.state}** | {run} | {result.note} |")
    text = "\n".join(lines)
    print(text)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            print(text, file=file)
    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as file:
            for name, value in outputs.items():
                print(f"{name}={value}", file=file)
    return verified == total


def main(args=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--readme", default="README.md", help="Markdown file to check")
    cli.add_argument("--branch", default="", help="fallback branch for unfiltered badges")
    cli.add_argument("--mode", choices=["strict", "report"], default="strict")
    options = cli.parse_args(args)
    path = Path(options.readme).resolve()
    if workspace := os.getenv("GITHUB_WORKSPACE"):
        if not path.is_relative_to(Path(workspace).resolve()):
            cli.error("the Markdown file must be inside the checked-out workspace")
    try:
        if not path.is_file() or path.stat().st_size > 1_048_576:
            cli.error("expected a readable Markdown file no larger than 1 MiB")
        badges = discover(path.read_text(encoding="utf-8"), options.branch)
    except OSError:
        cli.error("cannot read the Markdown file")
    except ValueError as exc:
        cli.error(str(exc))
    passed = report(check(badges))
    return 0 if passed or options.mode == "report" else 1


if __name__ == "__main__":
    sys.exit(main())
