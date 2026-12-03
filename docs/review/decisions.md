# 执行取舍

Ruling: use the newly initialized independent repository in place, on its dedicated development branch — there is no preexisting main checkout to isolate, avoiding a second divergent project path; cost if wrong: later worktree relocation may be needed.

Ruling: switch to hybrid execution for disjoint frontend/account and subscription domains under subagent-driven plan; one implementer subagent only, parent owns independent subscription domain and integration. No parallel implementation agents. Cost if boundary wrong: integration rework; shared schema/migrations/main remain parent-owned.

Ruling: extend the final correction with the smallest Windows portability change instead of leaving a documented platform unable to verify/build — this is a load-bearing residual in the artifact helper, and the user explicitly requested uninterrupted complete code delivery; cost if wrong: extra correction/review work, with Windows runtime still explicitly not_run on this host.

当前仅做本地代码交付，保留 development/full-product 分支，不合并、不推送或部署。
