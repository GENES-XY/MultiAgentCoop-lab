# 来源与权利说明

自研代码和文档公开展示，原权利人保留原有权利。本仓库未为自研部分授予额外的开源许可。下列上游组件及材料各自的许可保持有效。

## 代码核验

- 任务来自 [LiveCodeBench](https://livecodebench.github.io/)。候选基于 [CoSPlay 公开数据](https://huggingface.co/datasets/yomi017/CosPlay/tree/9833ff69af8b8fcdd2879f00099b679843b50cce/temp_data/main/Cosplay-7b/Cosplay_7b_LiveCodeBench_0/self_play_v2_rounds)。上游数据卡标注 MIT，附 [CoSPlay 项目的许可文本](third_party/cosplay-LICENSE)，来自[固定提交](https://github.com/sanae-ai/CosPlay/blob/11e3b1e244b0dd910af169a7d0b4743a8c26498d/LICENSE)。
- `coop_lab/workbench/static/one-check.json` 和 `coop_lab/workbench/selector_data.json.gz` 是本项目的派生评测记录，包含列内输出分组、选择、统计、耗时和验收结果。未附带完整题面、原始测试和候选源码。结果采用本项目的核验协议，不能当作官方排行榜分数。

## 对局与排程

- `battle-arena.jpg`、`battle-rules.mp4` 和 `battle-replay.mp4` 来自项目实验录屏及其截帧。游戏为 [Warzone 2100 4.7.0](https://github.com/Warzone2100/warzone2100/tree/4.7.0)，原作 Pumpkin Studios，由 Warzone 2100 Project 维护。相关权利归原权利人。随附上游 [COPYING](third_party/warzone2100-COPYING)、[COPYING.README](third_party/warzone2100-COPYING.README) 和 [COPYING.NONGPL](third_party/warzone2100-COPYING.NONGPL)。
- `rts_sample.json` 记录历史对局的决策现场和结果。游戏可执行文件、完整游戏资源和本地生成的模组未打包。原生对局导出的模组可能包含游戏脚本，再分发前请核对上游条款。
- `schedule.json` 为项目生成工单的排程运行记录。页面中的历史研究结果仅用于说明各自的实验条件。

## Python 依赖

源码安装使用 [PyYAML](https://github.com/yaml/pyyaml)。便携 ZIP 附带 PyYAML 的纯 Python 模块及对应发行版的 `yaml/LICENSE`。测试工具 pytest 不随便携包分发。
