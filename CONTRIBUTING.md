# Contributing

Open a pull request for one project at a time. Describe the behavior you changed, why it matters and how you checked it. Include a small regression test when practical.

Run the checks in that project's README. Use synthetic data and review the staged diff before publishing. From the repository root, `python3 infrastructure/scripts/check_publish.py` checks staged paths and common credential patterns. It cannot catch every sensitive value.

Use the [security reporting process](SECURITY.md) for private findings.
