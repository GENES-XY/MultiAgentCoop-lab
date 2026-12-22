# 开发、复查与发布

## 本地检查

推荐使用独立的 Python 3.11 环境。网页是原生 HTML、CSS 和 JavaScript，无前端构建步骤。

```bash
python -m pip install -r requirements-test.txt
python -m coop_lab.workbench --version
python -m coop_lab preflight
python -m pytest -q -rs tests
```

`preflight` 检查一个 CPU 子进程能否正常返回结果。它不会联网运行模型。发布版有两项可选的原始档案复核，缺少源档案时在 pytest 输出中显示 `SKIPPED`。真实容器验收还需要 Linux 和 Docker，缺少对应环境时按测试说明跳过。个人工作台的离线示例只用仓库内的派生数据。

## 代码目录

| 位置 | 职责 |
| --- | --- |
| [agent.py](../coop_lab/agent.py) | 标准离线实验与配对迭代的 JSON 命令行 |
| [submission.py](../coop_lab/submission.py)、[review.py](../coop_lab/review.py)、[exchange.py](../coop_lab/exchange.py) | 授权投稿、独立复验、只读快照与本机排名 |
| [coop_lab/workbench](../coop_lab/workbench/) | 本机服务、实验调度、策略版本、场景适配和审计 |
| [coop_lab/hub](../coop_lab/hub/) | 共享挑战页、站内或 GitHub 身份、审核、配额、限速和独立容器执行器，见[部署测试](hub-deploy.zh-CN.md) |
| [studio.py](../coop_lab/workbench/studio.py) | 单例检查、保存版本与同条件比较 |
| [challenges.py](../coop_lab/workbench/challenges.py) | 首批挑战定义、按评测器指纹缓存的反例索引与逐项复验 |
| [community.py](../coop_lab/workbench/community.py) | 标准挑战报告、策略与回执校验、离线贡献包交换和退步案例复算 |
| [selector.py](../coop_lab/workbench/selector.py) | 选点策略解释、留出评分、基线和按题重采样 |
| [study.py](../coop_lab/workbench/study.py) | 排程、RTS 和 CLI 的同证据对照 |
| [static](../coop_lab/workbench/static/) | 中文界面、图表、交互回放和公开展示数据 |
| [plugins.py](../coop_lab/plugins.py) | 受限 Python 语法与操作数限制 |
| `pilot`、`research_pilots`、`cli_handoff` | 配置、调用账本、预算控制、请求与恢复 |
| `coop_search`、`rts_lab` | 车间规则、消息计量和原生游戏适配 |
| [examples](../examples/) 和 [tests](../tests/) | 可上传的示例和离线回归测试 |

策略只能使用决策前可见的输入。修改评分条件、动作集合或实验输入时，同时维护单例调试和批量执行的一致性测试。版本比较依赖代码与数据摘要，升级后请为新实验另设数据根，保留原配置与原报告。

## 核验与归档

`scripts/build_one_check_showcase.py` 和 `scripts/build_selector_data.py` 记录了从研究档案生成公开派生数据的过程。重建需要研究者本地保留的原始档案。日常使用和测试不必执行重建脚本。

1. 检查 `git diff`、暂存文件和新增数据，排除个人路径、凭据和参与者资料。更新 `coop_lab.__version__`、网页版本、README 及 CHANGELOG。当前实验配置协议另有版本号。
2. 从待发布提交用 `git archive` 导出到空目录，在该目录执行上述测试。部分评测代码按文件字节校验，生成贡献包前请确认使用仓库规定的 LF 换行。在两个不同的数据目录中提交、复验和导回示例，确认 `examples/community-shop.json` 对应的工单 76100 可复现。若评测器变化，重新运行并导出示例，保留原始记录。
3. 提交后运行 `python scripts/package-coop-workbench.py`。脚本读取当前 Git 提交、附带本机 PyYAML 6.x 的纯 Python 文件和许可，生成 `output/Coop-Lab-v1.2.0-portable.zip` 和 `output/SHA256SUMS.txt`。只有 Git 已提交的文件会参与源码打包。
4. 在空目录解压 ZIP，使用 `python -S -m coop_lab.workbench --version` 和 `python -S -m coop_lab.workbench serve --port 8767` 检查便携启动，重新运行离线示例。核对包内 `checksums.json`。将通过检查的提交标记为版本标签，再将 ZIP 和校验文件作为 Release 附件。
5. 发布后重新下载附件，比较 SHA-256。Windows 可用 `Get-FileHash -Algorithm SHA256 .\Coop-Lab-v1.2.0-portable.zip`，Linux 可用 `sha256sum -c SHA256SUMS.txt`。

工作台只应在本地使用。开发数据路径和导出注意事项见[使用指南](guide.zh-CN.md)与[安全说明](../SECURITY.md)。
