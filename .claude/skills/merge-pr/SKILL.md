---
name: merge-pr
description: Merge a contributor's pull request once the maintainer has approved it - add the CHANGELOG credit, push it to the fork, approve the workflow runs, squash merge and thank the author. Use when the maintainer says to merge a PR, or approves a triage verdict of accept.
argument-hint: <PR number>
---

# Merge a contributor PR

Target: PR `$ARGUMENTS`. Merge only after the maintainer said so in this conversation; a triage verdict alone is not approval. No AI attribution in anything you push or post (see `AGENTS.md`).

1. **Fresh head.** Re-read the PR right before you start (`gh pr view N --json headRefOid,commits,mergeStateStatus,statusCheckRollup`). If the contributor pushed after the last review, review the new commits first (a merge of `main` alone needs no new review).
1. **Work in a worktree**, never in the main checkout: `git fetch -q -f origin pull/N/head:pr-N` and `git worktree add <scratch>/prN-merge pr-N`, with a path that does not exist yet.
1. **Credit.** Every CHANGELOG entry the PR adds ends with ` ([#N](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/N), thanks to [@author](https://github.com/author)).` Replace an issue link there with the PR link. Merge `origin/main` first when the PR conflicts; keep both sides and regenerate the snapshots instead of picking one side of `tests/snapshots/`.
1. **Check and push.** `uv sync --locked -q && ./scripts/check.sh`, commit (`docs: credit the contributor`), then push to the fork branch: `git push https://github.com/<author>/Webasto-Next-Modbus.git HEAD:<headRefName>`.
1. **CI.** Fork runs may wait for approval: approve each run listed by `gh run list --branch <headRefName> --status action_required` (`gh api -X POST repos/tomwellnitz/Webasto-Next-Modbus/actions/runs/<id>/approve`) after reading what the PR changes in `.github/`, `scripts/` or the dependencies. Then `gh pr checks N --watch` and confirm `mergeStateStatus` is `CLEAN`.
1. **Merge.** `gh pr merge N --squash --subject "<PR title> (#N)" --body "<one paragraph: what changes for users>"`. Post a short thanks that @-mentions the author, plus anything you promised (for example a hold on the release).
1. **Clean up.** `git pull --ff-only` in the main checkout, `git worktree remove --force <path>`, `git branch -D pr-N`. Close a linked issue only when the PR fully resolves it and the maintainer agrees.
