# 外部投稿部署与验收

默认 `python -m coop_lab.hub` 是可信团队的本机预览。接收外部策略时使用单独的 Linux 主机、独立数据目录和明确的 `--public-origin`。下列命令只配置共享协作区。不要转发个人工作台 8766 或预览端口。

| 模式 | 登录 | 评测 | 使用范围 |
| --- | --- | --- | --- |
| 默认或只加 `--cert --key` | 本站测试账号 | 同机子进程 | 可信本机测试 |
| `--public-origin` 加证书 | GitHub OAuth | 独立执行器逐项启动断网容器 | 在完成下述验收后小范围试用 |

浏览器经 HTTPS 到 Nginx，Nginx 通过验证证书的 HTTPS 连接本机网页服务。网页服务只写 SQLite，独立执行器读取已审核任务，不接收浏览器传来的命令。执行器和网页是两个受信任的进程，只有执行器用户有权操作 Docker。每份投稿和复验各用一个新容器。它只收到本次必要的投稿和父策略，不挂载宿主目录、数据库或 Docker 套接字。

## 一、本机离线检查

在项目根目录使用 Python 3.11+、PyYAML 6、pytest 和 OpenSSL。

```bash
python -m pytest -q -rs tests/test_hub.py tests/test_hub_security.py
```

测试生成临时证书并显式校验，不修改系统信任。GitHub 身份响应为本地替身，不读真实账号。默认跳过真实 Docker 测试。没有 OpenSSL 时另跳过证书相关测试，不能视为 TLS 验收通过。

## 二、先验收 Linux 沙箱

建议使用专用虚拟机、Docker BuildKit、cgroup v2 和 systemd。构建前核对 `.dockerignore` 仍在项目根目录，源码目录中没有个人文件。首次构建需要获取 Python 基础镜像和 PyYAML，执行阶段完全离线。由执行器用户在可信源码目录运行。

```bash
set -eu
test -f .dockerignore
docker build --pull -f deploy/Dockerfile -t coop-evaluator:local .
export COOP_SANDBOX_IMAGE="$(docker image inspect --format '{{.Id}}' coop-evaluator:local)"
python -m pytest -q -rs tests/test_hub_security.py::test_real_sandbox
```

必须看到 `1 passed`。该项先在容器内检查实际生效的 CPU、内存、交换空间、进程数、文件系统、用户、权限、系统调用过滤和网卡，再用两只新容器评测排程示例并核对复验一致。保存验收时的完整镜像 ID。若未通过，不要去掉检查来启动服务。尤其要确认 [Rootless Docker 的 cgroup 委派条件](https://docs.docker.com/engine/security/rootless/tips/#limiting-resources)。可用 [Docker 运行参数](https://docs.docker.com/reference/cli/docker/container/run/)核对配置。

| 控制项 | 默认值 |
| --- | --- |
| 每个任务 | 1 核、512 MiB、无额外 swap、48 个进程、最多 240 秒 |
| 文件与输出 | 只读镜像、128 MiB 临时目录、最多 16 MiB 结果与压缩档案、128 KiB 标准错误 |
| 每账号 | 滚动 24 小时 20 次贡献、6 次评测，同时排队和运行最多 2 次 |
| 全站 | 1 个串行执行器，排队和运行共 12 次。网页最多 32 个并行连接 |
| 请求 | 每个 IP 在 60 秒内最多 180 次读取、30 次其他写入、12 次身份请求。限速按单个网页进程计算，重启会重置 |
| 提交内容 | 请求体 100,000 字节以内，策略 16,000 字节以内，继续使用受限 Python 与标准离线评测 |

策略、复验、反例都计入贡献。策略在审核通过并入队时扣作者的评测次数，复验在入队时扣复验人次数。失败也计次。配额与入队记录一同提交，中断重启仍保留。执行器离线时可投稿和浏览，新增入队请求返回 503。执行中突然失联可能在最近一次工作租期结束后才显示离线，最长约 270 秒。重启执行器会标记中断任务，继续处理未运行的队列。

## 三、身份和证书

1. 准备专用域名。将下文和 [Nginx 模板](../deploy/nginx.conf)中的 `lab.example.org` 统一换成域名，配置站点证书及续期。保持后端仅监听回环地址，防火墙只对访问者开放 443。模板假设 Nginx 是第一层代理，覆盖 `X-Real-IP`，不能原样信任客户端转发头。
2. 按 [GitHub OAuth App 授权流程](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps#web-application-flow)创建专用应用。主页填 `https://lab.example.org`，回调填 `https://lab.example.org/api/github/callback`。使用服务管理器只给网页进程注入 `GITHUB_CLIENT_ID` 和 `GITHUB_CLIENT_SECRET`。不要写进源码、镜像、命令行、共享数据目录或日志。
3. 网页进程需要出站访问 GitHub 授权及用户信息端点。登录使用一次性 state、10 分钟 PKCE 和浏览器绑定，获取公开身份后丢弃令牌。无需仓库访问权限。站内使用固定数字 ID 署名，例如 `gh.123456`。改名不会迁移权限。生产登录不接受本机账号，审核权限只由管理员在服务器授予。
4. 给后端单独生成本机 TLS 证书。以下路径示例假定管理员已准备 `/etc/coop-lab`。私钥只允许网页服务读取，Nginx 需要读取后端公钥证书。到期前更换证书并重启网页服务和重载代理。

```bash
openssl req -x509 -newkey rsa:3072 -nodes -days 90 \
  -subj /CN=localhost -addext subjectAltName=DNS:localhost,IP:127.0.0.1 \
  -keyout /etc/coop-lab/backend.key -out /etc/coop-lab/backend.pem
```

## 四、先在受限网络启动

使用两个非特权系统账号，分别启动网页与执行器。两者只共享一个全新的本机状态目录，例如 `/var/lib/coop-hub`，设置共同组、目录权限 `2770` 和 `umask 007`。两个进程使用相同版本的只读源码及依赖。不共用网页密钥或 Docker 权限。以服务管理器管理重启。以下命令在各自的项目根目录执行。

```bash
# 执行器，使用上一步通过测试的不可变镜像 ID
umask 007
python -m coop_lab.hub worker --root /var/lib/coop-hub --image "$COOP_SANDBOX_IMAGE"
```

```bash
# 网页进程，先在服务配置中注入 GitHub 凭据
umask 007
python -m coop_lab.hub serve --root /var/lib/coop-hub --port 8768 \
  --public-origin https://lab.example.org \
  --cert /etc/coop-lab/backend.pem --key /etc/coop-lab/backend.key
```

把模板作为 Nginx 的 `http` 配置片段，检查证书路径和域名后执行 `nginx -t`，验证通过再重载。回调地址包含临时授权码，代理访问日志已关闭。检查错误日志、上游网关及监控系统也不会采集回调参数、Cookie 和正文。

管理员确认审核员首次登录后的数字 ID，再执行以下命令。撤销时将 `reviewer` 换成 `member`。两种操作都会立即注销该账号的会话。

```bash
python -m coop_lab.hub reviewer --root /var/lib/coop-hub --user gh.123456
```

## 五、放行前逐项验收

- 使用真实域名确认浏览器证书可信、回调成功。重新登录仍是同一固定署名。退出后无法继续投稿。普通成员看不到审核台和未公开的他人投稿。
- 使用三个独立身份依次完成投稿、他人审核、独立复验和审核复验。核对每次执行都有不同的任务目录，复验一致仍按一个策略计数。检查用量仅扣在对应账号。
- 检查独立执行器离线后不能新入队，恢复后可再次提交审核。验证代理拒绝超大请求，身份请求过密返回 429。确认只有一个网页实例和一个执行器访问这个数据目录。
- 成功任务的 `runs/<编号>/receipt.json` 含镜像 ID 和结果，`records.zip` 保存离线评测记录，`run.log` 保存限长错误输出。失败记录见贡献历程。不给外部用户提供原始压缩档案，不要在服务目录内直接解压。对数据卷设置总量上限，监控磁盘，定期备份数据库与任务目录。
- 先限制访问来源。出现异常时关闭代理入口，停止独立执行器，保留数据库和日志。不要把对外数据库切到预览模式。恢复前重新进行真实容器和授权验证。

当前方案面向单机、小规模协作。使用独立机器或虚拟机隔离其他项目，定期更新基础镜像和内核。持续增长的公开成果仍需监控看板响应大小、存储和审核积压。
