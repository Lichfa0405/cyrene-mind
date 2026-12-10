# GitHub 工作台约定（2026-12-05）

## 角色分配

· **GitHub** = 工作台。外部决策方（GPT）在这里读代码、开分支、推改动。
· **Gitee** = 定稿库。只有本机验收通过后才同步过去，对外一律看 Gitee。
· **本机 Gitea** = 备份镜像，跟着推。

## 对等定义

「两边对等」指两件事同时成立：

1 `main` 在 local / gitee / github / origin 四处 SHA 完全相同
2 子模块 `cyrene-memory` 的指针 = GitHub 该仓 main = 本地 HEAD，同为 `964036ef683f`

一条命令校验：

```
tools/sync_repos.sh --check
```

输出里四个 `✓ 一致` 加子模块那行 `✓ 三方一致`，才算对等。

## 外部在 GitHub 上的做法

· 直接读 `main`
· 改动一律开分支：`gpt/<主题>` 或 `s3/<编号>-<主题>`
· 推分支，不开 PR 也行，但要在回复里写明分支名和提交哈希
· **不要动 `main`，不要强推**

## 本机验收与同步

```
tools/sync_repos.sh --branches     # 看远端有哪些分支、是否已并入
git fetch github '+refs/heads/gpt/xx:refs/remotes/github/gpt-xx'   # 注意 + 号
git worktree add ../wt-verify gpt-xx
cd ../wt-verify && pytest / ruff / mypy     # 或在主工作区跑 sync_repos.sh --verify
tools/sync_repos.sh --push          # 合进 main 后推三仓，并自动复核一致性
```

若外部直接往 `main` 推了（应避免），本机这样收：

```
tools/sync_repos.sh --pull-gh
```

它只允许**快进**；一旦分叉立刻退出 2 并打印左右差异，绝不自动 merge/rebase。

## 为什么要留这道门

外部没有本机环境：268 条真实记忆库、506 个测试、插件重载、真实 pipeline 都在本机。
分支可以在 GitHub 上随便开，但「进 main」必须过三绿 + 数字复现。

这不是不信任，是因为改完跑不了的改动，返工率接近八成——今天五次外派里，凡是没复跑的都返工了。
