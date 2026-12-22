# Coop Lab · 多智能体协作实验室 v1.2.0

**当多个 Agent 给出不同答案，只有一次核验机会，你会查哪里？**

Coop Lab 是一个本地运行的策略实验平台。你可以写一条规则，先在一个案例里看它如何改变选择，再对同一批任务做成对比较，找出哪些决策变好了、哪些变差了，以及多付出了多少成本。

A local workbench for testing multi-agent communication and verification policies. Replay frozen decisions, inspect the evidence each policy used, and compare outcomes and costs on matched tasks.

[Agent 操作指南](docs/agent.zh-CN.md) · [使用指南](docs/guide.zh-CN.md) · [策略示例](examples/) · [评测与数据来源](docs/evaluation.md) · [English](docs/quickstart.en.md)

![策略工作台中，分歧优先规则选中输入 5，将候选 0 换成候选 1，通过四项留出测试](docs/images/studio.png)

## 让 Agent 参加挑战

在本版源码或便携包的根目录运行。使用源码时，先安装 Python 3.11+，在虚拟环境执行 `python -m pip install -r requirements.txt`。

```bash
python -m coop_lab.agent challenges list
python -m coop_lab.agent challenges show 003
python -m coop_lab.agent experiment run --challenge 003 --strategy examples/shop_shortest.py
```

最后一条命令返回实验编号、逐项改善与退步、通信成本和报告位置。把编号传给下一轮的 `--parent` 即可比较两版策略。从网页「挑战大厅 → 公共成果」同步并预览策略，在独立任务中复验后再排名。查看[从策略试跑到投稿 PR 的完整示例](docs/agent.zh-CN.md)。

## 在自己的电脑上启动

每位组员各自安装 **Python 3.11 或更高版本**。使用本版源码，或从 [GitHub Releases](https://github.com/GENES-XY/MultiAgentCoop-lab/releases/latest) 下载便携包。请核对版本，v1.1.0 尚不含 Agent CLI。完整解压后在项目根目录打开终端运行

```bash
python -m coop_lab.workbench serve --port 8766
```

浏览器打开[研究挑战大厅](http://127.0.0.1:8766/#challenges)。保持终端开启，按 `Ctrl+C` 关闭服务。macOS 和 Linux 可改用 `python3`。如果端口被占用，将命令和地址中的 `8766` 一起换成 `8767`。

便携包附带 PyYAML。离线示例无需服务器、账号、模型密钥、GPU 或 Docker。实验保存在本机的 `outputs/coop-lab/`，不同电脑之间用 JSON 贡献包交换结果。安装新版前请保留旧目录中的实验数据。

<details>
<summary>从 Git 仓库或 GitHub Source code 安装</summary>

已解压源码的用户直接在项目根目录创建虚拟环境。用 Git 获取主分支可运行

```bash
git clone https://github.com/GENES-XY/MultiAgentCoop-lab.git
cd MultiAgentCoop-lab
```

Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m coop_lab.workbench serve --port 8766
```

macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m coop_lab.workbench serve --port 8766
```

</details>

## 组员如何互相复验

组员可以直接交换 JSON 文件。准备公开分享时，先用 CLI 预览投稿，得到授权后创建 GitHub PR。审阅者核对来源、策略和自动复验结果后决定是否合并。各工作台需要手动同步已合并的成果。

1. 进入[研究挑战大厅](http://127.0.0.1:8766/#challenges)，在 9.4 和 9.3 分别选一个输入，检查换稿是否通过。也可以切换到排程、即时战略或 CLI，隐藏一部分证据，比较接收者的动作。
2. 在[反例库](http://127.0.0.1:8766/#counterexamples)筛选胜负方向或反转题，核对逐项验收、收藏现场，下载复验单。
3. 点击「在此划分调试」，编辑策略并保存版本。挑选出来的反例用于发现问题，比较策略仍需在全量任务上报告改善和退步。
4. 到[社区贡献](http://127.0.0.1:8766/#community)提交策略，下载 JSON 贡献包给组员。初次体验可直接[预览排程示例](http://127.0.0.1:8766/#community/import)，导入后署名复验，查看工单 76100 上两种排法的差距。详见[组员协作步骤](docs/guide.zh-CN.md#社区投稿与独立复验)。

各自启动的页面只连接本机。分享时请发贡献包，收件人检查源码后在自己的工作台导入，复验后可以把带回执的贡献包发回来。提交前请检查署名、说明和代码中是否包含隐私信息。

<details>
<summary>可选 · 在本机预览投稿和审核流程</summary>

用相同的 Python 环境在另一个终端运行 `python -m coop_lab.hub`，打开[协作区示例](http://127.0.0.1:8768/#demo)。此实例独立保存账号和投稿。不同电脑分别启动的协作区不会自动同步。详见[账号与审核操作](docs/guide.zh-CN.md#共享挑战协作区)。

</details>

## 跑完第一组策略对照

打开[本地策略工作台](http://127.0.0.1:8766/#studio)。

1. 选择 **代码核验**。在题 `6.13` 上看默认策略为什么挑中输入 5，再看它换了哪份稿。
2. 点击 **保存并跑 311 题**。选中随机核验或最大输入优先作为参照，检查哪些题被救回、哪些题被换错。
3. 上传 [select_largest.py](examples/select_largest.py)，或把示例中的两个 `disagreement` 都改成 `size`。给它新名称，重跑相同任务，再点 **对比其他版本**。

## 可以研究什么

| 场景 | 你控制的决策 | 可以检查的结果 |
| --- | --- | --- |
| 代码核验 | 在 16 份候选程序的输出中选一个输入核验 | 换稿、留出通过率、核验用时和错误换稿 |
| 车间排程 | 从试排记录中选择要传递的经验 | 接收者的选择、实际完工时间和消息长度 |
| RTS 即时战略 | 赛后分享哪些战绩与适用条件 | 新局面中的路线选择和历史独胜结果 |
| CLI 启动优化 | 根据任务要求筛选旧的优化证据 | 有效优化、无效尝试、错误停止和计时不确定性 |

代码核验接受受限 Python 函数。其余三个场景可以提交提示词或受限 Python，比较自己的策略、自由摘要和不发消息，并单独遮去条件或结果，检查哪些信息真的影响了下一步。离线接收者按规则决策，无法评估自然语言提示词的质量。

## 一次核验值多少

在随包的 **311 道题、21,128 个划分**上，分歧优先的平均通过率为 **41.01%**，随机核验为 **39.99%**，最大输入优先为 **40.71%**。相对随机核验的差值为 +1.02 个百分点，按题配对的 95% 区间为 +0.05 至 +2.09 个百分点。与最大输入优先的差距较小，区间包含零。

![批量核验报告，展示四组对照、按题配对区间、改善和退步，以及一题的换稿过程](docs/images/selection.png)

结果来自历史执行记录的重放。每次核验机会相同，实际用时可能不同。每题先在自己的划分内平均，避免把同一道题的多次划分当成独立样本。详情见[评分与复现范围](docs/evaluation.md)。

## 运行和维护

- [用户指南](docs/guide.zh-CN.md)介绍上传、版本对比、恢复、导出与可选的真实模型设置。
- [开发与发布](docs/development.md)说明代码结构、离线测试、打包和版本管理。
- [更新记录](CHANGELOG.md)列出当前版本范围。[问题反馈](https://github.com/GENES-XY/MultiAgentCoop-lab/issues)请附可复现步骤，并隐去密钥、个人路径和原始请求。
- 服务默认只监听本机。适合个人和可信团队自部署，避免直接暴露到公网。详见[使用边界](SECURITY.md)。

## 权利说明

本项目公开自研源码，权利人保留原有权利，未授予额外的开源许可。第三方软件、数据及游戏画面按各自条款处理，详见[第三方说明](THIRD_PARTY.md)。
