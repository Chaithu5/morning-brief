# Security policy

## Reporting a vulnerability

Please report security issues privately through [GitHub's private vulnerability reporting](https://github.com/Chaithu5/morning-brief/security/advisories/new), not in a public issue. Include what you found, how to reproduce it and its impact. You will get a reply within a few days.

## Scope

- The pipeline in this repository and its GitHub Actions workflow.
- The Mini App published at https://chaithu5.github.io/morning-brief/.

The news content itself comes from third-party feeds and is out of scope.

## How the project is protected

- No secrets are stored in the repository. The Telegram credentials live only in GitHub Actions secrets and are visible only to the jobs that send messages.
- Every workflow job starts with no permissions and asks only for what it needs. Actions are pinned to full commit SHAs.
- Dependabot watches the Python dependencies and the Actions. Secret scanning with push protection is enabled.
- The Mini App is published with a Content-Security-Policy that allows only its own scripts (by hash), its own files and Telegram's Mini App script.
