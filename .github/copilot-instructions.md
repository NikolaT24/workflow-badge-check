# Reviewing a badge change

- Keep the checker compatible with Python 3.10 and the standard library. Run `python3 -m unittest -v` offline. Add a fixture in `test_check_badges.py` for each new run state or Markdown form.
- Sample one head per repository and branch. Compare the full commit ID, workflow path, event and branch. A previous success cannot replace an unfinished or failed latest push.
- Send requests only to the GitHub.com REST API. Keep redirects disabled, check visibility before authenticated run lookups and keep tokens out of logs, summaries and fixtures.
- Treat the inputs and outputs in `action.yml`, the CLI exit codes and the job summary as one interface. Check report and strict mode separately.
