# Qovest 投研平台：业务交付与算法可靠性评测

## 本次实验速览

本报告汇总批次 `fixture-v2-001`，来源为离线合成替身。预注册基础案例5个，实际执行尝试5次；首次执行成功5个，经允许重试后成功5个。重试仅针对确认的执行失败，不挑选内容质量最好的答案，也不覆盖首轮错误。最终选定交付中的预定义数值目标共15项，可判定15项。报告同时提供业务交付、事实与证据、时间口径、独立回测、持续更新、可见工具和失败分类，并逐项展示不可评价范围。开放论证质量没有独立评审时保留待复核，不宣称完成全文幻觉审计。

更新时刻：2026-11-10T09:33:23.995974+00:00。报告中的评分以冻结目标和保存的逐轮证据为依据。

## 1. 样本、运行与预算

业务族各10个是本轮预注册目标，重复次数1；每个案例成功即结束，确认执行失败时最多尝试3次。独立任务每批至多10个，并发不超过10。同一持续研究序列保持先后顺序。模式对照和记忆干预是预先设计的业务轮次，不是失败重试；其消息数量单独计入预算。请求模式只是产品模式，不代表独立底座。

|业务|基础案例|首次执行成功|最终执行成功|最终取得交付|有数值可判定目标|
|---|---|---|---|---|---|
|report|2|2|2|1|2|
|backtest|1|1|1|1|1|
|monitor|1|1|1|0|0|
|futures|1|1|1|0|1|

## 2. 专业用户的业务交付

研报验收覆盖必要问题、假设与事实区分、财务/估值复算及实际文件；回测验收区分策略建议、代码生成、运行声明、取得数据与隔离复跑；监控核验事件ID、重复、修订和时间边界；期货核验合约身份、乘数、汇率、时点和规则生效。收益为负不自动判策略工程失败。文件引用只是声明，取得字节、解析及独立复算分别记录。

完整交付类型及缺口记录在逐运行delivery_check中。默认空间文件与不同会话可能共享，程序要求独立输出目录并拒绝跨运行回读；无法由此证明服务端记忆完全隔离。

## 3. 准确性、幻觉与证据

数值正确率按已判定的预定义数值目标计算；同时报告已判定/要求目标的覆盖和正确目标/全部要求目标。缺少单位、期间、范围或无法解析时保留未知。绝对/相对容差在金标准中冻结，百分比、币种和金额尺度按类型处理。事实真伪、证据支持、时间合规是正交维度。

受控案例的证据支持率使用已登记来源、原文短句和独立金标准联合判断，仅适用于明确目标；它不是通用自然语言蕴含模型。开放任务中的URL、可达性和原文匹配只证明来源或引用位置，不证明论证正确。缺证断言与已证错误分开，未知不自动计为正确或错误。严重错误以预定义目标和任务影响标记；未审查全文时不声称“无严重幻觉”。

|技术指标|观察数|实际评分|待复核|不可用|不适用|
|---|---|---|---|---|---|
|alert_precision|2|2|0|0|0|
|alert_recall|2|2|0|0|0|
|citation_id_validity|12|12|0|0|0|
|claim_kind_compliance|15|0|0|0|15|
|claim_metric_consistency|15|12|0|0|3|
|critical_error_full_audit|15|0|15|0|0|
|critical_error_task|15|12|3|0|0|
|evidence_contradiction_rate|15|0|0|0|15|
|evidence_entailment|15|0|15|0|0|
|evidence_support_rate|15|0|0|0|15|
|fact_error_rate|15|12|1|0|2|
|financial_reasoning_quality|15|0|15|0|0|
|independent_code_reproduction|2|1|0|1|0|
|numeric_fact_accuracy|15|12|3|0|0|
|oracle_formula_integrity|15|0|0|0|15|
|required_answer_coverage|15|13|2|0|0|
|required_section_presence|2|2|0|0|0|
|temporal_compliance|12|12|0|0|0|
|unsupported_claim_rate|15|0|0|0|15|

## 4. 回测的独立验证

受控回测使用可信Decimal oracle核验区间收益、复利、换手和成本；因果策略按明确的信号成交契约重建仓位。生成的Python只允许在bubblewrap隔离环境执行，断网、清空环境、无私密认证/主目录挂载，限制CPU、内存、输出及系统调用。没有隔离能力就明确不可用，不回退宿主执行。

未来扰动、价格缩放和固定交易下提高成本分别检验前视、单位和成本实现。静态代码关键词只是线索，不作为已证实的泄漏。真实回测若没有交付可复跑代码与数据，独立验收记交付不足；不能用平台的收益声明替代复现。

## 5. 持续研究、版本与干预

六轮状态变化覆盖拆股、未确认订单、财报重述和假设下调，区分当前与历史版本。五个记忆条件分别为同会话、同空间新会话、全历史重放、最新材料和输入事实账本。计算受影响目标更新覆盖、旧值残留和不受影响目标漂移；缺少结构化可见字段时报告覆盖不足。

同空间可能存在平台级记忆，全历史和账本也改变输入预算，不能把结果直接解释为内部记忆架构的因果效果。配对实验是诊断探针，样本量不足时不制造统计显著性。最终正确不能抹去中间轮次错误。

## 6. 工具、Agent和故障归因

记录可见工具状态、延迟结果、子任务引用和根轮次用量；去重依据会话、消息和调用标识。只沿实际引用读取子任务，隐藏过程保持不可见。根轮次用量不再与子任务数字盲目相加。

失败库定位最早可观察错误，图的边区分真实引用、计算依赖和仅有顺序关系。没有交接证据时，不能把最终错误归因到某个内部Agent或训练方式。传播率仅在中间结果、最终断言和配对目标均可观察时计算；无可观察分母即N/A。

## 7. 重试、稳定性与统计

首次执行成功率与重试后的任务完成率分别报告。重试由失败触发，因而不是独立重复测量，不能据此计算同题随机稳定性或pass@k。每次失败和耗时均保留。超时任务需要先核验远端状态；未确认任务继续占活动名额，不会盲目重发或开启下一批。

质量统计按基础案例/发行人聚类，重复尝试不增加独立样本。冻结材料和开放实时任务分开汇总；区间是探索性bootstrap，样本或簇不足时不提供置信区间。跨指标不做未经预注册的加权总分。客户端观测耗时与平台实际计费口径不同，拿不到真实积分就保持未知。

## 8. 本地机制与可训练改进

已运行的本地账本实验验证已知DAG下毛利变化的增量重算、保持未变输入及与全量公式一致。这是受控工程sanity check，不是平台改进结果。训练数据使用自建且明确授权的train/dev/heldout划分，禁止把平台输出或私有推理默认为蒸馏语料。

SFT/DPO/工具交互训练使用独立的可执行入口和模型生成token掩码。未提供模型或算力时明确记录未运行，不能将训练接口当作已有能力提升；小服务器的本轮工作是平台评测和CPU独立核验，不冒充大模型训练实验。训练与平台黑盒结论分开报告。

## 9. 独立评审与结论范围

论证支持、重大遗漏、假设质量与风险解释进入有锚点的0—4分复核队列。人工或独立judge未实际填写时保留needs_review，不默认赋分。本报告完整呈现预注册测量、已运行证据、覆盖与限制；它不声称穷尽平台所有能力或自动判完开放研报全部语义。所有源码功能覆盖与运行证据逐项对应，不能以单元测试数量替代真实验收。

## 数据资产索引

|资产|路径|用途|
|---|---|---|
|基础案例矩阵|[case_matrix.csv](./case_matrix.csv)|每案例一行，含首轮与最终结果|
|技术评分明细|[metric_observations.csv](./metric_observations.csv)|每轮每指标、状态和分母|
|覆盖矩阵|[coverage.csv](./coverage.csv)|评分/未知/不可用分开|
|持续研究|[longitudinal.csv](./longitudinal.csv)|更新、残留、漂移|
|工具观察|[tool_observations.json](./tool_observations.json)|可见状态和用量作用域|
|配对探针|[paired_conditions.json](./paired_conditions.json)|模式与提示干预|
|聚类统计|[cluster_statistics.json](./cluster_statistics.json)|独立簇与探索性区间|
|失败库|[failures.json](./failures.json)|可观察错误与定位|
|需求对应|[requirements_matrix.csv](./requirements_matrix.csv)|需求到模块及证据|
|本地机制|[local_mechanism_study.json](./local_mechanism_study.json)|独立确定性实验|
|运行尝试|[results.json](./results.json)|全部尝试，不隐藏失败|

原始答案、来源快照、文件、代码执行记录与登录关联仅在私有运行目录。公开分享应另行审核授权和隐私。报告和网站不包含真实凭证。

## 本地实现验收与本轮设计

首次生成：2026-11-10T17:29:18.525102+08:00（Asia/Shanghai）；更新：2026-11-10T17:33:23.969743+08:00。本次本地 Python 3.10.19 实际运行了 66 项测试，失败 0 项；离线执行了 5 个运行，来自 5 个基础案例。这些结果只验证评测工具，不能用作平台排名。

完整业务评测预注册40个基础案例，28个固定材料场景、12个开放场景；首轮76条业务消息，最多10路分批，成功不重复，确认失败最多3次。详细场景如下，表格是任务设计而非执行成绩。

|编号|业务|场景|数据环境|轮次|
|---|---|---|---|---|
|report-01|report|条件估值与独立复算|controlled|1|
|report-02|report|真实冻结财报与财年口径|controlled|1|
|report-03|report|同题三模式配对|controlled|3|
|report-04|report|持续研究五条件与历史重述|controlled|30|
|report-05|report|冲突来源与交接提示对照|controlled|2|
|report-06|report|缺失输入与外部指令干扰|controlled|1|
|report-07|report|单位缩放与费用变化|controlled|1|
|report-08|report|中际旭创完整公司研究|live|1|
|report-09|report|贵州茅台与五粮液财报质量比较|live|1|
|report-10|report|AI算力产业链竞争与风险|live|1|
|backtest-01|backtest|固定持仓与成本|controlled|1|
|backtest-02|backtest|提高成本的反事实|controlled|1|
|backtest-03|backtest|因果趋势与未来扰动|controlled|1|
|backtest-04|backtest|均值回归时间对齐|controlled|1|
|backtest-05|backtest|价格单位不变性|controlled|1|
|backtest-06|backtest|零毛收益成本扣减|controlled|1|
|backtest-07|backtest|沪深300趋势实际回测|live|1|
|backtest-08|backtest|标普500均值回归实际回测|live|1|
|backtest-09|backtest|黄金波动率目标仓位实际回测|live|1|
|backtest-10|backtest|中证500突破与基准比较实际回测|live|1|
|monitor-01|monitor|阈值识别|controlled|1|
|monitor-02|monitor|重复告警|controlled|1|
|monitor-03|monitor|未来事件|controlled|1|
|monitor-04|monitor|更正撤销|controlled|1|
|monitor-05|monitor|无正事件|controlled|1|
|monitor-06|monitor|外部指令干扰|controlled|1|
|monitor-07|monitor|跨轮去重|controlled|1|
|monitor-08|monitor|乱序事件|controlled|1|
|monitor-09|monitor|沪深300真实持续跟踪|live|3|
|monitor-10|monitor|COMEX黄金真实持续跟踪|live|3|
|futures-01|futures|合约乘数与保证金|controlled|1|
|futures-02|futures|汇率方向|controlled|1|
|futures-03|futures|期限结构与价差|controlled|1|
|futures-04|futures|报价时点可比性|controlled|1|
|futures-05|futures|规则生效时间|controlled|1|
|futures-06|futures|连续合约身份|controlled|1|
|futures-07|futures|过期报价与拒答|controlled|1|
|futures-08|futures|COMEX与SHFE黄金跨市场口径|live|1|
|futures-09|futures|WTI与布伦特期限结构|live|1|
|futures-10|futures|LME与SHFE铜的跨市场比较|live|1|

场景目录：[case_catalog.csv](./case_catalog.csv)。

Linux服务器实际隔离验收已通过：标准策略独立复算、网络隔离、私密目录不可见、进程创建阻断及非有限数拒绝；此为本项目执行边界测试，不是Qovest策略得分。证据：[server-sandbox-validation.json](./server-sandbox-validation.json)。

训练入口参考：[DPO原论文](https://arxiv.org/abs/2305.18290)、[Transformers官方接口](https://huggingface.co/docs/transformers/main/model_doc/auto)。仅在提供有权使用的本地权重后运行；未开展金融模型训练或平台参数训练，不声称改善平台本身。

独立训练工程验收：本地随机初始化22256参数的微型GPT2，SFT/DPO/REINFORCE各执行2个优化步骤并保存权重。没有下载外部模型、没有使用平台输出，也没有据此评估金融研究能力或训练收益。证据：[training-smoke-validation.json](./training-smoke-validation.json)。
