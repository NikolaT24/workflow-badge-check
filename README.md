# Workflow Badge Check

[![Tests](https://github.com/NikolaT24/workflow-badge-check/actions/workflows/ci.yml/badge.svg?event=push)](https://github.com/NikolaT24/workflow-badge-check/actions/workflows/ci.yml)

**Which commit earned that green check?** A workflow can pass on Monday and skip Tuesday’s change because of a path filter. The badge still has a successful run to show. This action reads the badges in a Markdown file, looks up each branch head, and links it to the latest push run for that workflow.

[See a real profile audit](https://github.com/NikolaT24/NikolaT24/actions/runs/52709418619) · [Run the offline demo in Codespaces](https://codespaces.new/NikolaT24/workflow-badge-check)

Run `python3 demo.py` to see the same successful run turn stale when the branch moves. The demo passes synthetic runs through the Action’s own comparison function. It uses no token or network access. The Codespace runs the offline tests on creation.

Here’s a sample report for three workflows on the same branch.

| Workflow | Branch head | Latest push run | Result |
| --- | --- | --- | --- |
| tests.yml | `bb40ad8e` | `bb40ad8e` passed | **verified** |
| docs.yml | `bb40ad8e` | `a24ddf15` passed | **stale** |
| build.yml | `bb40ad8e` | `bb40ad8e` queued | **pending** |

## Add it to a repository

Save this as `.github/workflows/check-badges.yml`. Run it from **Actions → Check README badges → Run workflow** to inspect the job summary. The weekly run uses the same settings.

```yaml
name: Check README badges
on:
  workflow_dispatch:
  schedule:
    - cron: '17 6 * * 1'

permissions:
  contents: read
  actions: read

jobs:
  check:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6
        with:
          persist-credentials: false
      - uses: NikolaT24/workflow-badge-check@v1.0.0
        id: badges
        with:
          mode: report
          token: ${{ github.token }}
```

Start in `report` mode to see which paths intentionally skip builds. Use `strict` to fail when any badge lacks a successful run for the sampled commit. Checking from inside a workflow whose own push badge you display will usually find that run pending. Run the audit separately.

## Choose the inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `readme` | `README.md` | UTF-8 Markdown file in the checked-out workspace, up to 1 MiB. |
| `branch` | Repository default | Fallback for badges with no branch filter. An explicit badge branch always wins. |
| `mode` | `strict` | Both modes report every result. An invalid file or no supported badges fails either mode. |
| `token` | Empty | Optional read-only GitHub token. Omit for anonymous public queries. |

Outputs are `total`, `verified`, `stale`, `pending` and `all-verified`. For example, `steps.badges.outputs.all-verified == 'true'` means every distinct workflow and branch passed. Results are printed to the log and written to the job summary, including links to the sampled commits and runs.

## What gets checked

Use inline Markdown images, by themselves or linked to the workflow they display. Multiple badges on a line are fine. These examples target the same workflow.

```markdown
![Tests](https://github.com/owner/repo/actions/workflows/ci.yml/badge.svg?branch=main&event=push)
[![Tests](https://github.com/owner/repo/actions/workflows/ci.yml/badge.svg)](https://github.com/owner/repo/actions/workflows/ci.yml)
```

- The check always asks about **push** runs. If a badge omits the event, GitHub may also display other events. Use `event=push` to make the filter explicit. Badges specifying another event are rejected.
- Use ordinary ASCII workflow filenames ending in `.yml` or `.yaml`. Branches can contain letters, digits, dots, underscores, hyphens and slashes. The scanner skips fenced examples and inline code. HTML, reference-style images and third-party badges are outside its scope.
- Each distinct branch is sampled once. The action requests the latest push run separately for each workflow and checks its path, branch, event and full commit SHA. A push between API requests can change the result. Rerun after the push finishes.
- `verified` means the workflow concluded successfully. It does not evaluate individual jobs, test coverage or badge image caching. `stale` means a different commit, even if the run passed. `pending` means the current run is unfinished. `missing` means no push run was returned. Completed failures, skips and cancellations retain their GitHub conclusions.
- `unavailable` means GitHub could not supply a usable result. Check access, names or API limits. Other workflows are still checked.

## Run locally

Use Python 3.10+ and the standard library. The composite action also needs Bash. Queries go only to the GitHub.com REST API. If you supply `BADGE_TOKEN` locally or the `token` input in Actions, the checker confirms the repository is public before requesting runs. It follows no redirects and executes no code from the inspected repositories.

```sh
python3 check_badges.py --readme README.md --mode report
python3 -m unittest -v
```

The test suite runs offline. The CLI exits with 0 for a passing check or a completed report, 1 for an unverified strict check, and 2 for invalid input. See [GitHub’s badge syntax](https://docs.github.com/en/actions/how-tos/monitor-workflows/add-a-status-badge) and [workflow runs API](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow).

## License

[MIT](LICENSE) © 2026 Nikola Topalov
