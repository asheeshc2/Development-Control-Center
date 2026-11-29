## GitHub integration

The repository remote is connected and GitHub Actions CI is required on main. Main is protected: changes are expected through pull requests, the test status check must pass, conversations must be resolved, and force pushes/deletions are disabled. One maintainer approval is not required because this repository currently has a single operator.

The dashboard can create and merge pull requests through the authenticated GitHub CLI on the server. Both operations require an approved, task-bound approval record and consume it exactly once.

Publish approval target format:

    asheeshc2/Development-Control-Center:feature/my-branch->main

Merge approval target format:

    asheeshc2/Development-Control-Center#123

For each operation, create the approval against the exact task and target, approve it in the dashboard, copy the Approval ID from the approval queue, then submit the GitHub form. PR merge is still blocked by GitHub until required CI passes.

API routes:
- POST /api/integrations/github/pr
- POST /api/integrations/github/merge
- POST /api/approvals/{approval_id}/consume (generic single-use approval consumption)
