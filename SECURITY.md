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
- The `state` branch holds the SQLite database and 15-day archive; it should have branch protection enabled to prevent force-pushes.
- Payload dates are validated against YYYY-MM-DD format to prevent path traversal in JSON exports.

## Known operational constraints

**CSP via meta tag only:** The Mini App's Content-Security-Policy is set via `<meta http-equiv>` tag, not an HTTP header. Modern browsers prefer HTTP headers for full enforcement. GitHub Pages does not expose the `Content-Security-Policy` HTTP header option; upgrading to a custom domain with repository Actions deploy would enable this. Until then, the meta tag provides basic protection but not complete edge-case coverage.

**15-day rolling archive:** Published JSON files are retained for 15 days and then deleted. If a corrupted briefing is published, it remains live for up to 15 days. Manual rollback is documented below.

## Remediation steps (operator-initiated)

**Rotate the Telegram bot token (if exposed in git history):**
1. In Telegram BotFather: `/start` → `/mybots` → select the bot → `Edit Bot` → `Revoke current token` → confirm.
2. Copy the new token from BotFather.
3. In GitHub repository: Settings → Secrets and variables → Actions → Update `TELEGRAM_BOT_TOKEN` with the new value.
4. Verify the next scheduled run (or manually trigger the workflow) succeeds with the new token.

**Enable branch protection on `state` branch:**
1. In GitHub repository: Settings → Branches → Add branch protection rule.
2. Branch name pattern: `state`.
3. Require a pull request before merging (optional for a single-operator project, but recommended).
4. Require status checks to pass before merging (if CI runs are configured for state branch commits).
5. Include administrators (checked).
6. Restrict who can push to matching branches (if desired).
7. Create.

**Manual rollback for corrupted published JSON:**
1. Identify the corrupted date(s) in `site/data/`.
2. Check out the `state` branch locally: `git checkout state`.
3. Find the last good version of the JSON for that date in git history: `git log --oneline -- site-data/YYYY-MM-DD.json`.
4. Restore: `git show <commit>:site-data/YYYY-MM-DD.json > ../site-data/YYYY-MM-DD.json` (from the state branch worktree).
5. Commit and push: `git add site-data/YYYY-MM-DD.json && git commit -m "rollback YYYY-MM-DD"`.
6. The next CI run (or manual trigger of the `build` job) will re-publish the restored file to GitHub Pages.
