# Coop Lab 1.2.0

[中文主页](../README.md) · [Download](https://github.com/GENES-XY/MultiAgentCoop-lab/releases/latest)

Coop Lab is a local workbench with a Chinese interface for comparing how agents communicate evidence and choose what to verify. You can change a rule, replay its decision on one example, and compare it against other policies on the same tasks.

## Run offline

The Agent CLI requires version 1.2.0. Check the version of the release before downloading. See the [CLI guide in Chinese](agent.zh-CN.md) for comparing two revisions, previewing a PR and reproducing a contribution. Run `python -m coop_lab.agent challenges list` to get started.

With Python 3.11 or later installed, extract `Coop-Lab-v1.2.0-portable.zip` and change into the folder containing `START_HERE.txt`. The portable build includes PyYAML. When using a Git checkout or GitHub's source archive, install `python -m pip install -r requirements.txt` first.

```bash
python -m coop_lab.workbench serve --port 8766
```

Open [the strategy editor](http://127.0.0.1:8766/#studio) in a browser. Keep the terminal open. No GPU, Node.js, model credentials or paid inference are required for the offline examples.

## Reproduce a teammate's experiment

Each person runs a separate local workbench. Open [Community → Import](http://127.0.0.1:8766/#community/import) and preview the included [scheduling example](../examples/community-shop.json). Review the policy, import it, and click **启动独立复验** to rerun it locally. Inspect order 76100 to see how a reproducible strategy can still perform worse. Use **下载贡献包** to share a JSON file with your teammate. Local workspaces do not sync automatically.

## Try a policy

1. Choose **代码核验** (code verification). Each task has 16 candidate programs. Your function receives the size of each available input and the pattern of output agreement. It may select a single input to verify.
2. Click **调试一个案例** to inspect the selected input, the resulting submission and its held-out checks. Then click **保存并跑 311 题** to run all 21,128 splits across 311 tasks.
3. Compare the disagreement policy with uniform random verification, largest input first and retaining the original submission. Upload [select_largest.py](../examples/select_largest.py) for a second policy and compare the two reports.
4. Try the [scheduling](../examples/shop_shortest.py), [RTS](../examples/rts_wins.py) or [CLI](../examples/cli_match.py) examples. These experiments trace recommended evidence, message delivery, receiver action and final outcome. Offline receivers use deterministic rules and cannot validate prompt quality.

The replay data contain derived decisions and outcomes. No raw candidate code or private request logs are bundled. Scores average splits within a task before averaging tasks. Repeatedly tuning a policy on these tasks makes the results exploratory.

Data stay in `outputs/coop-lab/` by default. Keep the service on loopback and use only trusted files. See [usage boundaries](../SECURITY.md) and [third-party notices](../THIRD_PARTY.md). The project publishes source for inspection without granting additional licensing rights.
