# 执行中的取舍

Ruling: use the newly initialized independent repository in place, on its dedicated development branch — there is no preexisting main checkout to isolate, avoiding a second divergent project path; cost if wrong: later worktree relocation may be needed.

Ruling: switch to hybrid execution for disjoint frontend/account and subscription domains under subagent-driven plan; one implementer subagent only, parent owns independent subscription domain and integration. No parallel implementation agents. Cost if boundary wrong: integration rework; shared schema/migrations/main remain parent-owned.

当前仅做本地代码交付，保留 development/full-product 分支，不合并、不推送或部署。
