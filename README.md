# Coop Lab · 多智能体协作实验室

**当多个 Agent 给出不同答案，只有一次核验机会，你会查哪里？**

Coop Lab 是一个本地运行的策略实验平台。你可以写一条规则，先在一个案例里看它如何改变选择，再对同一批任务做成对比较，找出哪些决策变好了、哪些变差了，以及多付出了多少成本。

A local workbench for testing multi-agent communication and verification policies. Replay frozen decisions, inspect the evidence each policy used, and compare outcomes and costs on matched tasks.

[下载 v1.0.0](https://github.com/GENES-XY/coop-lab/releases/tag/v1.0.0) · [使用指南](docs/guide.zh-CN.md) · [策略示例](examples/) · [评测与数据来源](docs/evaluation.md) · [English](docs/quickstart.en.md)

![策略工作台中，分歧优先规则选中输入 5，将候选 0 换成候选 1，通过四项留出测试](docs/images/studio.png)

## 五分钟跑完第一组对照

安装 **Python 3.11 或更高版本**。从 [Release](https://github.com/GENES-XY/coop-lab/releases/latest) 下载 `Coop-Lab-v1.0.0-portable.zip` 并完整解压，在含 `START_HERE.txt` 的目录运行以下命令。便携包已附带 PyYAML，离线示例无需 API 密钥、GPU 或 Node.js。

```bash
python -m coop_lab.workbench serve --port 8766
```

浏览器打开 [本地策略工作台](http://127.0.0.1:8766/#studio)，保持终端运行。macOS 和 Linux 可按环境改用 `python3`。

1. 选择 **代码核验**。在题 `6.13` 上看默认策略为什么挑中输入 5，再看它换了哪份稿。
2. 点击 **保存并跑 311 题**。选中随机核验或最大输入优先作为参照，检查哪些题被救回、哪些题被换错。
3. 上传 [select_largest.py](examples/select_largest.py)，或把示例中的两个 `disagreement` 都改成 `size`。给它新名称，重跑相同任务，再点 **对比其他版本**。

<details>
<summary>从 Git 仓库安装</summary>

```bash
git clone https://github.com/GENES-XY/coop-lab.git
cd coop-lab
python -m venv .venv
# Windows PowerShell 使用 .\.venv\Scripts\Activate.ps1
# macOS / Linux 使用 source .venv/bin/activate
python -m pip install -r requirements.txt
python -m coop_lab.workbench serve --port 8766
```

GitHub 自动生成的 Source code 包也需要安装依赖。若 8766 被占用，修改命令中的端口和浏览器地址。用 Ctrl+C 关闭服务。

</details>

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
- [更新记录](CHANGELOG.md)列出当前版本范围。[问题反馈](https://github.com/GENES-XY/coop-lab/issues)请附可复现步骤，并隐去密钥、个人路径和原始请求。
- 服务默认只监听本机。适合个人和可信团队自部署，避免直接暴露到公网。详见[使用边界](SECURITY.md)。

## 权利说明

本项目公开自研源码，权利人保留原有权利，未授予额外的开源许可。第三方软件、数据及游戏画面按各自条款处理，详见[第三方说明](THIRD_PARTY.md)。
