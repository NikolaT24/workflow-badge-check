"""Replay a skipped build and a new push using synthetic GitHub run metadata."""

from check_badges import Badge, assess


def replay():
    badge = Badge("example/project", "tests.yml", "main")
    first, skipped, latest = "a" * 40, "b" * 40, "c" * 40
    green = {
        "id": 1, "path": ".github/workflows/tests.yml", "event": "push",
        "head_branch": "main", "head_sha": first,
        "status": "completed", "conclusion": "success",
    }
    queued = {**green, "id": 2, "head_sha": latest, "status": "queued", "conclusion": None}
    passed = {**queued, "status": "completed", "conclusion": "success"}
    for label, head, runs in (
        ("First build passes", first, [green]),
        ("Next commit skips CI", skipped, [green]),
        ("Next push queues", latest, [queued, green]),
        ("New build passes", latest, [passed, green]),
    ):
        yield label, head, runs[0]["head_sha"], assess(badge, head, runs).state


if __name__ == "__main__":
    print(f"{'Synthetic event':22} {'Branch':10} {'Run':10} Verdict")
    for event, branch, run, state in replay():
        print(f"{event:22} {branch[:8]:10} {run[:8]:10} {state}")
