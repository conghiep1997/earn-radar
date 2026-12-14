# Action plan: scheduled scan workflow

1. Add a GitHub Actions workflow for 10-minute and manual scans, with Python 3.12, editable dev install, and pytest.
2. Force Telegram notifications on in a runner-temporary config and pass all required credentials through GitHub Secrets.
3. Inspect the diff for secrets and generated data, run the test suite, then commit, push, and open a PR to `main`.
