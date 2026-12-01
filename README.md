# Qovest Research Evaluation

**[查看在线测评报告 · GitHub Pages](https://fduhcshi.github.io/qovest_test/)** — 27 个实测案例、评估方法、案例解读和交互图表。

金融智能体研究工作台，沿两条主线评价：专业用户实际获得的研报、回测、监控和期货分析；算法研究员关注的事实、证据、时间、代码、工具、状态更新与失败传播。复杂研究使用深度模式，并在固定案例内安排轻量、标准、深度的对照。

本轮正式设计为 **40个基础案例，四业务族各10个；28个固定材料、12个开放场景**。每个案例成功执行一次即可；确认执行失败最多尝试3次，保留全部尝试；10个一批、最多10个独立任务并发。40个案例包含预注册对照与多轮更新，首轮共76条业务消息，文件采集另计。平台内部子任务数量不由这个并发上限控制。

合成工具链验收见 [演示页面](docs/demo.html)。真实批次的报告、网站和审计材料位于各自私有运行目录。没有额外LLM API也能完成规则检查、独立复算、统计和报告；开放语义质量需要独立评审，未经填写始终保留待复核。

## 已有27案例的阶段性实证分析

当前真实结果入口为 `docs/stage27/index.html`，对应文稿为 `reports/report_20261112_155013_stage27.md`。报告包含原评分、单位校准、题面歧义的对称排除、文件验收、独立回测、持续研究、模式诊断及一手来源抽查。页面直接离线打开，不需要启动服务。

```bash
# 需先具备已授权的私有冻结记录；不会调用平台或执行生成代码
python scripts/analyze_stage27.py --snapshot <私有冻结批次目录> --output outputs/stage27
python scripts/build_stage27_report.py
```

这是一份事后诊断报告。原始回答、提示及旧评分不变；不把校准后的数值匹配率当成全文正确率，也不把AI辅助定向审阅冒充独立人工盲审。公开派生数据与原始账号关联数据分开保存。

## 安装与离线验收

```bash
conda activate py310
python -m pip install -e '.[dev]'
python main.py doctor
python -m pytest
bash scripts/run.sh replay --max-cases 5 --experiment-id offline-001
```

需要Python >=3.10；macOS/Linux可用。参数统一读取 `configs/default.yaml`，可选YAML递归覆盖，命令行只覆盖显式参数。`uv.lock`锁定依赖；可使用 `uv sync --frozen --extra dev --python <解释器>`。普通评测不加载训练依赖、不需要GPU。

启动器选择 `QOVEST_PYTHON`、已激活Conda、已激活venv、项目`.venv`、系统Python。Python和Shell前后台使用相同入口，不自动安装依赖。

## 私密配置

```bash
cp .env.example .env
# 本地编辑器填写 API_BASE_URL；多研究空间时填写 API_WORKSPACE_ID
bash scripts/run.sh auth import
bash scripts/run.sh doctor --online
```

凭证保存在 `.private/session.cookies`，通过 `.env` 中的 `AUTH_COOKIE_FILE` 引用。不要把真实值写入命令行、YAML、源码或公开文稿。`.env*`（空模板除外）、`.private/`、`data/`、`work/`、`outputs/` 和原始内部实施规格默认忽略。环境变量优先于`.env`。原始运行材料不因为能够导出就自动适合公开。

## 正式40案例

```bash
# 日期改为实际信息截止时点；数据构建不访问平台、不生成研究结果
python main.py dataset research40 --as-of 2026-11-10T17:30:00+08:00
python main.py plan --config configs/profiles/research40.yaml
bash scripts/run.sh --background run --online \
  --config configs/profiles/research40.yaml --experiment-id research40-001
```

`configs/profiles/large.yaml`现在与`research40.yaml`相同，避免误用旧的大规模设置。默认重复次数为1。重试针对确认的执行失败；内容错误、收益为负或交付不足是评测结果，不会通过反复生成挑选最好答案。提交结果不确定时查询已有会话和稳定消息标识，无法核验则暂停新批次；不会把超时直接当作远端失败。

五种持续研究条件包含同会话、同空间新会话、全历史重放、只允许最新输入的提示约束、结构化事实账本。所有新会话仍在同一空间，不能据此宣称消除了空间记忆。模式与提示对照为诊断探针，信息预算不完全相同，不作内部架构因果结论。

## 后台运行、进度和停止

```bash
python main.py status --experiment-id research40-001
tail -f outputs/research40-001/run.log
# job编号以后台启动输出为准
python main.py process status --job-id <job编号>
python main.py cancel --experiment-id research40-001
# 需要再次运行时显式清除停止标志，保留原始设计与提交意图
python main.py resume --online --clear-stop \
  --config configs/profiles/research40.yaml --experiment-id research40-001
```

后台输出实际PID、日志与退出状态。关闭聊天/SSH会话不会停止服务器任务。程序每30秒更新进度报告和网页，每1800秒写 `health.json` 和追加 `health.jsonl`，包括案例进度、远端未知状态、CPU、内存峰值与文件描述符；无需聊天窗口参与。服务器宕机不会自动恢复进程，需要使用resume。 独立巡检脚本为 `scripts/watch_run.py`，按冻结配置每1800秒核验后台任务PID并记录 `watchdog.json/jsonl`；任务结束后自行退出。它只观察，不提交或重试研究。

`cancel`先写停止标志，阻止新提交，再对本批已知会话调用平台原生停止并核验快照；不是清空整个账号。`process stop`只核验PID后停止本地进程，不能代替平台停止。状态不明时保留检查点和远端未知。

会话每5分钟正常检查，保存服务端真正下发的更新，支持凭证文件热加载。每批提交前检查积分服务状态与余额；收到平台明确的积分不足或计费受限错误时暂停整批，不进行业务重试，也不把这类失败当作模型答题能力错误。正常访问不能保证延长固定到期时间；失效后等待更新，不伪造续期，也不静默重复昂贵研究。

## 独立验收与评分

```bash
python main.py collect --online --experiment-id research40-001
python main.py score --experiment-id research40-001
python main.py review export --experiment-id research40-001
# 实际填写独立评审意见后导入，不填项仍保持待复核
python main.py review import --experiment-id research40-001 \
  --path outputs/research40-001/review-template.json
python main.py report --experiment-id research40-001
```

数值、金额尺度、币种、期间、范围、时间合规、事件报警、必要拒答和分类在冻结目标上评分；同时报告正确率和可评价覆盖。证据引用存在与来源可达不等于支持全文结论。全文论证、重大遗漏与完整严重错误审计进入有锚点的独立复核包。

生成文件按独立目录采集，记录取得字节、哈希和解析状态；文件路径声明不等于交付。源码只在Linux bubblewrap沙箱执行，清空环境、断网、不挂载主目录与凭证，设置CPU/内存/输出限制及系统调用过滤。沙箱缺失就标不可用，不回退到宿主执行。

Linux执行器依赖系统 `bubblewrap`、`prlimit` 及x86_64用户命名空间。部署完成后可运行：

```bash
python scripts/server_smoke.py
```

回测用Decimal参考实现检验净收益、费用和换手；另做未来价格扰动、价格尺度和提高成本的变形测试。开放策略需要实际交付代码与输入，缺少时明确记交付不足。沙箱复跑成功只证明契约下复现，不等于已经证明策略无所有形式的数据泄漏或可交易。

## 研究输出

每次运行自动生成：

- `manifest.json`、环境/代码/任务指纹、SQLite提交意图和逐轮公开证据。
- `summaries/report_YYYYMMDD_HHMMSS.md`：完整方法、业务与技术结果、覆盖及局限。
- `case_matrix.csv`：基础案例首轮/最终完成、尝试数和全部错误。
- `metric_observations.csv`、`coverage.csv`、`longitudinal.csv`：逐轮评分、分母和持续更新。
- `failures.json`、`tool_observations.json`、`paired_conditions.json`、`cluster_statistics.json`：诊断、可见工具、配对探针和探索性区间。
- `local_mechanism_study.json`、`training_readiness.json`、`requirements_matrix.csv`：本地重算、训练资源与需求对应。
- `review-template.json/jsonl`：实际独立评审队列。
- `site/index.html`：可移动、离线打开的网站，按业务/模式/状态筛选，导出CSV及ECharts图表PNG。全套资源随目录分发。

首次成功与重试后完成分别统计；条件触发重试不用于pass@k或随机稳定性。按基础案例/发行人聚类，簇不足时不输出置信区间。平台计费和隐藏Agent状态不可见时保持未知，不推断内部训练方式。

## 独立训练研究

```bash
python main.py training prepare
# 在具备模型与算力的独立环境安装，可选、不用于服务器平台评测
python -m pip install -e '.[training]'
# 修改configs/training.example.yaml的本地权重与输出路径
python main.py training fit --training-config configs/training.example.yaml
```

实现SFT、冻结参考模型DPO和安全计算器环境中的两步REINFORCE；损失只作用于模型动作，工具观察不计监督损失。权重只从本地加载，禁用远端代码和自动下载。自建90个合成训练开发样例按公司组分为60/15/15，属于同模板工程验收数据，不宣称跨模板泛化。持出评测案例和平台输出禁止用于训练。

正式平台评测不启动模型训练：未提供业务模型权重，也没有相应训练算力配置。另外已在本地随机初始化22,256参数的微型GPT2，实际验收SFT、DPO及REINFORCE各2个优化步骤与权重保存；这只验证训练工程，不证明金融能力或训练收益。训练接口不代表已有训练收益；本地依赖账本实验也不代表改善了Qovest。DPO依据[原论文](https://arxiv.org/abs/2305.18290)，模型加载遵循[Transformers官方接口](https://huggingface.co/docs/transformers/main/model_doc/auto)。

## 开源与发布

```bash
python scripts/audit_public.py
```

扫描公开候选文件，不回显秘密；它不替代完整密钥与Git历史审计。GitHub Pages 的发布源为 `main` 分支的 `/docs` 目录，首页打开 27 个案例的报告。第三方 ECharts 许可证随资源分发。
