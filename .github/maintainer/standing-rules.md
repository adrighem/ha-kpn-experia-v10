# Maintainer Standing Rules

- External pull requests may be merged after a full review of the diff and provenance (workflows, dependencies, scripts, binaries, credential or network access) and passing checks. If merging is not viable, use the pull request as implementation input and say why.
- Credit external authors in the changelog for every bullet they touch.
- Get explicit human approval before any public action: comments, labels, closures, PRs, releases.
- Keep changes scoped and covered by tests when component behavior changes.
- Avoid committing generated dependency trees, scratch probe output, local credentials, or live-router artifacts.
- Before merging a branch, compare `custom_components/experiaboxv10/manifest.json` against the current release and `origin/master`.
