# 规划器知识体系（顾问建议落档）

> 最后更新：2026-12-25。来源：2026-12-25 codex 顾问咨询（只读沙箱、未改文件）——回答的是元问题「规划器游戏知识/常识不足如何系统性解决」，不是具体施工方案。以下为提炼，实施状态以 02-roadmap 为准。

## 核心判断

知识还没有成为规划器的计算能力：LLM 能读 Markdown ≠ 规划器会用知识。长期目标 = **领域模型 + 候选方案搜索 + 独立验证 + 实测反馈**的闭环；LLM 只负责理解目标、选策略、处理例外。

## 知识六层

| 层 | 类型 | 载体 | 用途 |
|---|---|---|---|
| L0 | 基础不变量 | 类型/断言/数学函数 | 正确性基础 |
| L1 | 游戏事实 | 版本化 JSON/YAML + 运行时快照 | 真实游戏参数 |
| L2 | 机制模型 | Python 纯函数 | 对象如何相互作用 |
| L3 | 规划策略 | 参数化算法/模板 | 生成候选方案 |
| L4 | 案例库 | 场景快照 + 评价指标 | 参考与基准 |
| L5 | 经验教训 | Markdown + 结构化记录 | 失误、证据、修复 |

判别标准：「明天升级/启用改机制 MOD 还成立吗？」五分类：数学不变量 / 项目不变量（ghost-only 等）/ 引擎与 API 契约（方向编码）/ 原型与运行时事实（供电范围）/ 经验与策略（布局）。**不要把实测经验自动升格为永恒不变量。**

## 事实带证据

每条重要事实：`value` + `unit` + `scope`（版本/环境）+ `evidence`（来源、验证方式）+ `status`：verified / documented / inferred / assumed / unknown / conflicting / stale + `regression_test`。规划器应能回答「这个方案依赖了多少未验证假设」。

版本门控看 `EnvironmentFingerprint`（精确版本、扩展、MOD、启动设置、自研 mod 与协议版本、原型摘要），按依赖局部失效，不整库作废。

## 注入：结构化事实 + 参数化模型 + 可执行规则注册表 + Markdown 检索

- Markdown 是解释层；重要知识走晋升流程：经验 → 可验证命题 → 分类（事实/机制/约束/策略）→ 补来源与反例 → 结构化事实或 Python → 回归测试 + 注册 → 参与规划与验收。
- `checks` 从自然语言升级为结构化 `CheckResult`（rule_id / phase / status / actual / required / evidence），阶段：Preflight / Structural / Functional / Performance / Pre-commit / Post-build / Operational。规则适用必执行，不靠 LLM 想起。
- RAG 先做确定性索引（tags / applies_to / related_rules / related_incidents / versions），语义检索殿后；关键硬约束不依赖召回。

## LLM 分工

LLM 主导：理解目标、定优化目标与偏好、检索经验、提出新策略、解释失败。确定性程序独占：原型参数读取、坐标/方向/空间计算、拓扑与容量、硬约束判定、验收。

规划器演进为 **Generator / Validator / Scorer** 三分离：硬约束不可被高分抵消；无合格候选返回 `NO_FEASIBLE_PLAN` / `INSUFFICIENT_EVIDENCE`。先做多策略枚举 + 参数搜索 + 局部改进，不急 CP-SAT/MILP。

## 经验回流

每个坑要有可验证归宿：Incident ID / 症状 / 根因 / 范围 / 复现 / 自动发现 / 规划期预防 / 回归测试 / 状态。造成真实失败的问题，没有自动检测前不算解决。四类测试：单元、性质（Hypothesis）、场景回放（真实快照离线重放，保护质量指标而非复刻坐标）、游戏内集成。

## 防假阳性验收

- 验证器独立于生成器，从原始快照重新推导指标，不信生成器自报。
- 覆盖率先定数学定义：空间覆盖率 `|R ∩ ∪Cᵢ| / |R|`；加权覆盖率按矿量。分母来源、截断、去重、计划 vs 实建状态都要声明。**`survey_resources` 的逐点 `list` 受 limit 截断（meta.truncated），截断时覆盖率必须是 UNKNOWN，不得用残缺 list 当分母。**
- 吞吐分四级：Theoretical / Predicted / Observed / Sustained；理论能力不能证明运行验收。
- 验收状态：PASS / FAIL / UNKNOWN / NOT_APPLICABLE / PENDING；关键规则 UNKNOWN 不折算 PASS。
- 生命周期：PLANNED → VALIDATED → GHOST_PLACED → BUILT → FUNCTIONAL → PERFORMANCE_VERIFIED，四个不同证据。
- 建后闭环：plan 与施工记录关联，Expected vs Actual 差异按根因分类（事实/模型/感知/生成器/验证器/快照/执行器/运行条件），异常先成待验证假设，复现验证后再晋升规则。

## 防幻觉

- `describe_prototype` 升级为规划输入管道：规划器声明所需事实 → FactResolver 查缓存/探测/标定 → 缺失明报。关键约束禁无声猜测值。
- Lua→RCON→Python 统一区分 PRESENT / ABSENT / UNSUPPORTED / ERROR / INCOMPLETE；false / nil / 0 / 空数组 / 截断不得混为一谈。
- LLM 记忆只适合提出待验证假设；静态属性查原型、API 契约查匹配版本文档与源码、动态行为受控实测、世界状态用带时间戳快照。

## 路线图

| 优先级 | 内容 | 验收目标 |
|---|---|---|
| **P0** | 独立验证器、质量指标、真实场景回放 | 不改旧算法也能识别低质量方案并解释原因 |
| **P1** | 版本化事实层、原型自动探测、契约测试 | 关键参数缺失/版本不匹配时明报未知，不静默通过 |
| **P2** | 多候选生成、确定性评分、建后反馈 | 同一快照能比较多方案并解释选择；无合格方案时拒绝宣称成功 |

不优先：大规模扩写 Markdown、先上向量数据库、微调专用 LLM、通用规则 DSL、完整模拟器、强化学习、立即全面重写。

> 事实有来源，机制有模型，方案有验证，经验有回归。
