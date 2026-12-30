"""Offline behavior checks, including the composite action's two output files."""

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import check_badges as app
from demo import replay


HEAD = "a" * 40
OTHER = "b" * 40
CI = app.Badge("owner/repo", "ci.yml", "main")
URL = "https://github.com/owner/repo/actions/workflows/ci.yml"
IMAGE = f"![CI]({URL}/badge.svg?branch=main&event=push)"


def run(**changes):
    return {
        "path": ".github/workflows/ci.yml", "head_sha": HEAD, "id": 42,
        "head_branch": "main", "event": "push", "status": "completed",
        "conclusion": "success", **changes,
    }


class ReadmeTests(unittest.TestCase):
    def test_profile_table_with_multiple_badges_and_a_repeated_link(self):
        image = f"[{IMAGE}]({URL})"
        second = image.replace("ci.yml", "release.yaml")
        row = f"| **[repo](https://github.com/owner/repo)** | {image} {second} |"
        self.assertEqual(app.discover(row + "\n" + image),
                         [CI, app.Badge("owner/repo", "release.yaml", "main")])

    def test_explicit_branch_wins_over_fallback(self):
        mixed = IMAGE.replace("branch=main&event=push", "event=push&amp;branch=release%2Fv1")
        self.assertEqual(app.discover(mixed, "dev")[0].branch, "release/v1")
        unfiltered = f"![CI]({URL}/badge.svg)"
        self.assertEqual(app.discover(unfiltered, "dev")[0].branch, "dev")
        self.assertEqual(app.discover(unfiltered)[0].branch, "")

    def test_examples_and_unrelated_images_are_ignored(self):
        for text in ("![logo](https://other.invalid/badge.svg)", f"`{IMAGE}`",
                     f"````markdown\n```\n{IMAGE}\n````", f"~~~\n{IMAGE}\n~~~"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "no inline"):
                app.discover(text)

    def test_unsupported_badges_are_not_silently_counted_as_passes(self):
        for image in (f"[{IMAGE}]({URL.replace('ci.yml', 'release.yaml')})",
                      IMAGE.replace("push", "pull_request"), IMAGE.replace("main", "main&branch=dev"),
                      IMAGE.replace("main", ".."), IMAGE.replace("main", "release%2F..%2Fmain"),
                      IMAGE.replace("main", "%0A%7C"), IMAGE.replace("ci.yml", "../ci.yml"),
                      IMAGE.replace("owner/repo", "owner/..")):
            with self.subTest(image=image), self.assertRaisesRegex(ValueError, "line 2"):
                app.discover(IMAGE + "\n" + image)


class RunTests(unittest.TestCase):
    def test_demo_distinguishes_a_skipped_build_from_a_queued_one(self):
        steps = list(replay())
        self.assertEqual([state for _, _, _, state in steps],
                         ["verified", "stale", "pending", "verified"])
        self.assertEqual([head == run_sha for _, head, run_sha, _ in steps],
                         [True, False, True, True])

    def test_matching_success(self):
        self.assertEqual(app.assess(CI, HEAD, [run()]).state, "verified")

    def test_another_commit_is_stale_even_if_an_earlier_run_passed_on_this_head(self):
        result = app.assess(CI, HEAD, [run(head_sha=OTHER), run(id=41)])
        self.assertEqual(result.state, "stale")
        self.assertIn(OTHER[:8], result.note)
        self.assertEqual(result.run, 42)

    def test_queued_rebuild_cannot_inherit_success(self):
        for status in ("queued", "in_progress", "waiting"):
            current = run(status=status, conclusion=None)
            self.assertEqual(app.assess(CI, HEAD, [current, run(id=40)]).state, "pending")

    def test_conclusions_are_preserved(self):
        for outcome in ("failure", "cancelled", "skipped", "timed_out", "neutral"):
            current = run(conclusion=outcome)
            self.assertEqual(app.assess(CI, HEAD, [current, run(id=39)]).state, outcome)

    def test_missing_run(self):
        self.assertEqual(app.assess(CI, HEAD, []).state, "missing")

    def test_mismatched_metadata_fails_closed(self):
        for change in ({"head_branch": "other"}, {"path": ".github/workflows/other.yml"},
                       {"event": "schedule"}, {"head_sha": "bogus"}, {"id": "42\nfoo=bar"},
                       {"status": None}, {"conclusion": "unknown"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                app.assess(CI, HEAD, [run(**change)])


@patch.dict(os.environ, {"BADGE_TOKEN": ""})
class ClientTests(unittest.TestCase):
    @patch.dict(os.environ, {"BADGE_TOKEN": "fixture"})
    @patch.object(app, "build_opener")
    def test_api_uses_a_fixed_host_and_does_not_follow_redirects(self, opener):
        client = opener.return_value
        client.open.return_value = io.BytesIO(b'{"private":false}')
        self.assertEqual(app.github("repos/owner/repo"), {"private": False})
        request = client.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/owner/repo")
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture")
        self.assertIsNone(opener.call_args.args[0].redirect_request(
            request, None, 302, "", {}, "https://unrelated.invalid/"))

    def test_workflows_share_one_head_and_use_workflow_specific_runs(self):
        repo = "repos/owner/repo"
        responses = {
            repo: {"private": False, "default_branch": "main"},
            repo + "/branches/main": {"commit": {"sha": HEAD}},
            repo + "/actions/workflows/ci.yml/runs?branch=main&event=push&per_page=1":
                {"workflow_runs": [run()]},
            repo + "/actions/workflows/docs.yml/runs?branch=main&event=push&per_page=1":
                {"workflow_runs": []},
        }
        badges = [app.Badge(CI.repo, CI.filename, ""), CI, app.Badge(CI.repo, "docs.yml", "main")]
        checks = app.check(badges, responses.pop)
        self.assertFalse(responses)
        self.assertEqual([r.state for r in checks], ["verified", "missing"])

    def test_branch_with_slash_is_encoded_for_both_calls(self):
        branch = "release/v1"
        responses = {
            "repos/owner/repo/branches/release%2Fv1": {"commit": {"sha": HEAD}},
            "repos/owner/repo/actions/workflows/ci.yml/runs?branch=release%2Fv1&event=push&per_page=1":
                {"workflow_runs": [run(head_branch=branch)]},
        }
        checks = app.check([app.Badge(CI.repo, CI.filename, branch)], responses.pop)
        self.assertEqual(checks[0].state, "verified")

    def test_bad_response_does_not_hide_the_next_repository(self):
        def fetch(path):
            if "owner/other" in path:
                raise HTTPError(path, 403, "rate limit", None, None)
            if path.endswith("branches/main"):
                return {"commit": {"sha": HEAD}}
            return {"workflow_runs": [run()]}

        checks = app.check([app.Badge("owner/other", "ci.yml", "main"), CI], fetch)
        self.assertEqual([r.state for r in checks], ["unavailable", "verified"])
        self.assertIn("403", checks[0].note)

    @patch.dict(os.environ, {"BADGE_TOKEN": "fixture"})
    def test_private_repository_is_skipped_before_requesting_runs(self):
        responses = {"repos/owner/repo": {"private": True}}
        result, = app.check([CI], responses.pop)
        self.assertEqual(result.state, "unavailable")
        self.assertFalse(responses)


class ActionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.readme = self.root / "README.md"
        self.readme.write_text(IMAGE, encoding="utf-8")
        self.outputs = self.root / "outputs"
        self.summary = self.root / "summary"
        env = patch.dict(os.environ, {
            "GITHUB_WORKSPACE": str(self.root),
            "GITHUB_OUTPUT": str(self.outputs), "GITHUB_STEP_SUMMARY": str(self.summary),
        })
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, mode, state):
        result = app.Result(CI, state, "Sample", HEAD, 42)
        with patch.object(app, "check", return_value=[result]), redirect_stdout(io.StringIO()):
            return app.main(["--mode", mode, "--readme", str(self.readme)])

    def test_strict_writes_run_link_and_outputs_before_failing(self):
        self.assertEqual(self.invoke("strict", "pending"), 1)
        self.assertIn("/owner/repo/actions/runs/42", self.summary.read_text())
        self.assertIn("/commit/" + HEAD, self.summary.read_text())
        self.assertEqual(self.outputs.read_text().splitlines(), [
            "total=1", "verified=0", "stale=0", "pending=1", "all-verified=false",
        ])

    def test_report_mode_keeps_the_negative_result(self):
        self.assertEqual(self.invoke("report", "stale"), 0)
        self.assertIn("stale=1", self.outputs.read_text())
        self.assertIn("all-verified=false", self.outputs.read_text())

    def test_strict_success(self):
        self.assertEqual(self.invoke("strict", "verified"), 0)
        self.assertIn("all-verified=true", self.outputs.read_text())

    def test_report_mode_still_rejects_empty_input(self):
        self.readme.write_text("No badge")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            self.invoke("report", "verified")
        self.assertEqual(exc.exception.code, 2)

    def test_file_outside_the_workspace_is_rejected(self):
        self.readme = self.root.parent / "other.md"
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            self.invoke("report", "verified")
        self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
