# 用 Agent 参加研究挑战

同一份策略可在命令行和中文工作台中查看。命令在项目根目录执行，Python 3.11+。源码安装需要 `python -m pip install -r requirements.txt`。便携包已带 PyYAML。下面的本机示例只用离线评测器。

## 先试一次

```bash
python -m coop_lab.agent challenges list
python -m coop_lab.agent challenges show 003
python -m coop_lab.agent leaderboard 003
python -m coop_lab.agent experiment preview --challenge 003 --strategy examples/shop_shortest.py
python -m coop_lab.agent experiment run --challenge 003 --strategy examples/shop_shortest.py
```

每条成功命令输出一份 UTF-8 JSON。`run` 保存版本并返回 `job`、`version`、本机报告路径、成绩和 `comparison`。参数和运行错误返回非零状态，复验完成但未一致时返回 2。`--root` 放在子命令前，默认值为 `outputs/coop-lab`。在另一个终端启动 `python -m coop_lab.workbench serve --port 8766`，即可从[工作台](http://127.0.0.1:8766/#community/public)查看同一数据目录。

| 挑战 | 输入模板 | 参照和收益 |
| --- | --- | --- |
| 001 核验选点、002 胜负反转 | `examples/select_disagreement.py`、`examples/select_largest.py` | 311 道题各自先平均，再对题等权。比较分歧优先，增益单位为百分点，成本为历史核验秒数 |
| 003 车间排程 | `examples/shop_shortest.py` | 6 对工单，参照为自由摘要模拟组。节省工期为正，成本为平均消息字节数 |
| 004 即时战略 | `examples/rts_wins.py` | 8 个历史现场，独胜率差以百分点表示，成本为字节数 |
| 005 CLI 排障 | `examples/cli_match.py` | 18 个合成计时现场，达标率差以百分点表示，成本为字节数 |

003–005 使用规则接收者和同一份证据做七组对照，主比较为完整信息下的自定义策略和自由摘要模拟规则。`--kind prompt` 可检查提示词交付，离线模式无法检验语义优劣。样例只用于开发，重复调试后的收益需在独立数据上重新检验。

## 让 Agent 迭代

把下面一段交给有本地文件和终端权限的 Agent。网页「复制 Agent 指令」也能生成对应挑战的任务。

> 阅读挑战 003 和示例策略，提出一个可解释的改动。在 outputs/my-agent/ 中保存两个独立的受限策略文件。先 preview，再 run，第二次使用第一轮的 job 作为 --parent。分析哪些工单改善了、哪些退步了、消息增加多少字节。保留两次记录。使用我的署名准备投稿并预览，先停在预览阶段。

把 `JOB1`、`JOB2` 替换为前后两轮返回的编号。`--parent` 接受实验编号，工作台会自动关联父策略版本。

```bash
python -m coop_lab.agent experiment history 003
python -m coop_lab.agent experiment run --challenge 003 --strategy outputs/my-agent/v2.py --parent JOB1
python -m coop_lab.agent experiment analyze --job JOB2 --against JOB1
```

`gain` 始终以正数表示改善。`better`、`worse`、`tied` 分别统计改善、退步和持平的题目或现场数量。`wins`、`losses` 各列最多五例。指定上一版后，`cost_change` 表示新成本减旧成本。比较会核对挑战编号、评测条件、输入证据、验收数据和案例集合。查看 `report` 指向的本机报告可进一步定位消息、动作和各组结果。

## 本地投稿演练

用 `YOUR_LOGIN` 代替示例中的署名时，请填写自己的 GitHub 用户名。`JOB2` 可换成任一已完成的标准实验编号。

```bash
python -m coop_lab.agent contribution export --job JOB2 --author YOUR_LOGIN --note "分享工期最短的排法，检查在新工单上是否仍有用"
python -m coop_lab.agent contribution submit --id ITEM_ID
```

第一步生成 `id` 和 `file`，默认保存在 `outputs/coop-lab/outbox/contributions/<挑战>/<内容摘要>.json`。用返回的 `id` 替换 `ITEM_ID`。第二步只做本地预览，输出 `published=false` 以及待公开的 `payload`。也可以直接传 `--file`。在网页「社区贡献」完成标准评测和投稿后，也能从本机策略详情复制预览命令。

投稿文件只含一份策略、署名、说明、结果摘要和校验字段。请自行逐字检查，特别是策略源码中的注释和版权。记录来源和改动，确认有权公开。不要附带工作目录、凭据或原始日志。

### 模拟另一位组员

```bash
python -m coop_lab.agent --root outputs/peer sync --from-dir outputs/coop-lab/outbox/contributions
python -m coop_lab.agent --root outputs/peer leaderboard 003
python -m coop_lab.agent --root outputs/peer contribution verify --id ITEM_ID --author Peer --out outputs/peer/receipt.json
python -m coop_lab.agent --root outputs/peer leaderboard 003
```

导入本地目录不会联网。也可直接运行 `python -m coop_lab.agent --root outputs/peer contribution verify --file examples/community-shop.json --author Peer`。请先查看源码。每次复验都会重新执行，生成不同的任务编号。回执可通过「社区贡献 → 导入贡献包」带回原工作区。

| 判定 | 含义 |
| --- | --- |
| `matched` | 新任务与作者的评测条件、逐题决策、成绩、基线、成本和质量一致 |
| `different` | 同条件下存在差异，保留结果供排查 |
| `incompatible` | 评测器、输入证据或场景条件不同，建议核对版本 |
| `needs_review` | 报告质量需复查 |
| `unverified` | 尚无当前版本的独立本机复验 |

排名范围是当前快照、当前挑战和同一评测条件。核对采用新任务与独立记录，不能凭不同署名推断由两个独立的人完成。外部回执不计本机成绩。内置示例不排名。数据源切换会替换公共列表，本机实验和已导入贡献仍保留。

用于系统联调的投稿，请将说明以 `【验收示例】` 开头。它们会正常复验和同步，复验一致后也不进入排名。

## 实际提交 GitHub PR

这一步涉及对外公开。先确认维护者已把 V1.2 及工作流部署到主分支，完成 Linux Docker 验收。安装 [GitHub CLI](https://cli.github.com/)，执行 `gh auth login` 并核对账号。普通参与者先在个人账号 Fork 原仓库，保持同名。仓库所有者使用独立投稿分支。

```bash
python -m coop_lab.agent contribution submit --id ITEM_ID --publish
```

明确允许创建个人 Fork 时可以追加 `--create-fork`。发布调用 [gh api](https://cli.github.com/manual/gh_api)，向专用分支新增单个 JSON 文件，再向 `GENES-XY/MultiAgentCoop-lab` 的 `main` 创建 PR。不会暂存当前目录、强推、合并 PR 或调用模型。署名必须和 gh 当前账号相同。网络中断时可用原命令重试，相同分支会核对变更并复用开放的 PR。出现非预期差异时请人工检查分支。

## 独立复验与公共同步

1. [复验工作流](https://github.com/GENES-XY/MultiAgentCoop-lab/tree/main/.github/workflows) 使用 `pull_request` 事件与只读权限。它从基线提交构建评测器，仅从投稿 Git 对象读入新增的 JSON，检查路径、文件模式、大小、账号、摘要和策略。混入代码、覆盖已有文件或未通过复验的投稿会失败。首次外部贡献可能需维护者在 GitHub 批准工作流运行。
2. 受限策略在从基线构建的无网络、只读、限额容器内重新执行，隔离条件不满足就停止。任务摘要列出结果和差异字段。维护者应按 [GitHub Actions 安全建议](https://docs.github.com/en/actions/reference/security/secure-use) 检查工作流和改动范围，确认最新提交的 `reproduce` 通过后再人工合并投稿。该工作流只对投稿路径触发，直接设为所有 PR 的必需检查会影响普通代码改动。
3. 合并后执行 `python -m coop_lab.agent sync`，或在「公共成果」点击「从 GitHub 同步」。只读固定仓库的公开主分支，锁定提交后逐个核对 Git 文件摘要。最多 200 份策略，每份最多 96 KiB。网络、解析或校验失败保留旧快照。同步不会上传个人实验或执行策略。
4. 首次同步时若主分支尚无投稿，页面会保留练习示例。已有快照则跟随主分支更新，撤下的策略从列表移除。本机实验和回执仍会保留。
5. 其他人可以阅读源代码、导入并启动独立复验。当前页面展示作者声明和本机复验情况，不会把仓库合并或外部回执当作本机已验收。覆盖本地发行版之前保留旧工作区，跨版本实验可能需要重新评测。

若匿名同步遇到 GitHub 访问限流，先确认本机已登录 `gh`。在项目目录运行 `python -m coop_lab.agent sync --gh`，使用自定义工作区时在 `sync` 前加相同的 `--root`。命令只用登录状态读取官方仓库的主分支提交和目录，策略文件仍从对应的公开版本下载并核对摘要。刷新工作台即可看到同步结果。

本地验证可运行 `python -m pytest -q tests/test_agent.py`。这些测试使用临时 Git 仓库、模拟的 GitHub 返回和本地评测器。独立容器验收参见[部署与安全检查](hub-deploy.zh-CN.md)。
