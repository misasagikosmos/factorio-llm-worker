# 路线图：factorio-llm-worker

> 最后更新：2026-12-25（P8 工厂/铁路联合规划落地；pytest 148 passed；实机 dry-run 验收通过）

## 决定记录（2026-12-24，顾问评审 + 用户拍板：全部按推荐）

| # | 议题 | 决定 |
|---|---|---|
| 1 | survey 形态 | 拆为 survey_terrain / survey_resources / survey_infra 三件，各带 meta（truncated 等），不再有单个 survey_area |
| 2 | 规划计算器位置 | 放 Python（纯函数，可单测），Lua 只做游戏内事实读写 |
| 3 | 写操作模型 | 无状态 + 幂等重放：preview/dry_run -> apply(items)，按 (name, position, direction) 幂等；不引入服务端 plan_id 状态 |
| 4 | Phase 1 起点 | 先做 1a 结构地基（config.py、tools/ 拆包、common.lua、版本门控、knowledge manifest + Resources），再做 1b 勘测 |
| 5 | Phase 0 doctor 实测 | 与 Phase 1b 联调时一起验，不单独开一次游戏 |

## Phase 0 — 骨架（已落地）

- [x] 设计文档、mod dispatch + ping、Python doctor/ping/package-mod、RCON/bridge 单测（11 passed）
- [x] 验收（2026-12-24）：doctor OK（mod 0.1.0 / Factorio 2.1.28 / tick 33613942），版本门控生效

## Phase 1a — 结构地基（新增，先于勘测）

- [x] config.py 收敛 RCON 配置（消除 cli.py / server.py 重复的 make_*）
- [x] tools/ 拆包（common / perception / placement / planning / station / rails），server.py 只做 build_app
- [x] mod/scripts/common.lua：surface 解析、逐段 safe()、broad 扫描+按 name 手筛、can_place 双重校验、JSON 安全序列化
- [x] 版本门控：doctor 断言 protocol >= 1 且 Factorio 2.1；tools/common.py 的 MIN_PROTOCOL 检查
- [x] knowledge/manifest.json（topic -> 文件、适用版本、来源坑号）+ resources.py 注册 MCP Resources + 完整性测试
- [x] 验收：pytest 30 passed（含工具注册/schema、manifest 完整性、lupa 跑 common.lua）；doctor 版本断言生效；Resources 列全 6 个 topic；不加新游戏工具
  - 注：lupa 加入 dev 依赖；doctor 实测仍待 Phase 1b 托管时验（离线时只验到连接失败路径）。

## Phase 1b — 勘测 + 知识注入

- [x] survey_terrain：地形（水/悬崖/树/岩石）、障碍
- [x] survey_resources：矿区形状（bbox/余量/富集度）
- [x] survey_infra：最近铁路端点 / 最近电网（network id）/ 最近有电 roboport 与物流网络材料
- [x] describe_prototype：查原型事实（耗电、吞吐、max_distance、mining area），不硬编码数值
  - 离线部分完成：handlers/perception.lua（移植自 ../tools/mine_upgrade/survey_*.lua）+ Python 工具（走 gated_call）；pytest 35 passed，fake game 测试覆盖三件 survey 与 describe_prototype。
- [x] 验收（2026-12-24 实测，无头服务器）：铁矿基地 `{{440,-180},{640,480}}` 三件 survey 对齐——铁矿 bbox (509.5,-106.5)-(579.5,421.5)、总量 25,089,151、电网 id 1、roboport (550,-20) 能量 100MJ、物流网 2（rail=11015）与历史 `survey_*.lua` / `verify_P5` 一致；census 与资源数差 2 格系两次运行间钻机挖矿所致（直接探针 bad=0）。
  - 自主重启已学会：`tools/restart_game.py`（RCON `/save` 备份 -> SIGTERM -> `--start-server` 带 `--rcon-bind`/`--rcon-password` -> 轮询 doctor），实测全自动通过。

## Phase 2 — 基础操作封装

- [x] place_ghost_checked（can_place 双重校验 + 落位回读）、build_plan_ghosts（无状态幂等模型：preview -> apply）
- [x] 钻机/皮带/杆/变电站/roboport 的摆放工具（方向语义查原型，不凭记忆）
- [ ] 验收：在存档副本摆一组钻机+干线 ghost，机器人建成后配对/端点/供电全验通过；材料不足时明说不硬摆（ghost-only 冷启动风险）
  - 部分验收（2026-12-24 实测，无头服务器）：(960,300) 3x express-transport-belt + big-electric-pole，preview 4 -> apply 4 placed 全 verified=true、drift=false -> re-apply 4 exists；测试 ghost 已全部清除（共 12 个）。
  - 修复：placement.lua 的 .5 偏移用 floor 按格匹配（容差 0.5 会误判相邻格 ghost 为已存在）；pytest 43 passed。
  - 待补：有 roboport 覆盖区域的机器人建成端到端验收（配对/端点/供电），测试区无物流网覆盖故暂缓。

## Phase 3 — 规划计算器（dry_run）

- [x] plan_mine：输入 survey_* 结果 -> 候选方案（钻机填法、双干线、通电/通网/通车路径、材料清单、检查项），不自动执行
- [x] plan_station：装车臂逐节覆盖 + 信号链参数（阈值入参）
- [ ] 验收：对一个新矿区给出方案，人工改一处后执行，验证失败时能定位到知识文件对应陷阱
  - 部分验收（2026-12-24 实测，无头服务器）：真机 survey 铁矿基地（2066 格、25,089,130）喂 plan_mine -> 264 台钻机、双干线瓶颈警告、变电站辐射/物流已覆盖/铁路待延伸；plan_station(threshold=960) 两节车厢覆盖 + C2/C1 链规格正常。pytest 53 passed。
  - 待补：人工改一处方案后实际执行 + 失败定位到知识文件陷阱的完整工作流验收（依赖 Phase 4 执行工具）。

## Phase 4 — 复合执行

- [x] rail_extend_greedy（端点贪心）、configure_station_chain（箱链 -> C2 -> C1 -> 车站 + 写后验信号）
- [x] 验收（2026-12-24 实测，无头服务器）：贪心单步复现（stub 直轨 (453,75) end 0 -> `curved-rail-a@(453,72)d0` verified）；
  链配置 verified（三线 connected）；**P=20 活信号**：常量组合器 `iron-ore=19200` -> C2 `signal-0=19201` -> C1 `/960` ->
  车站 `signal-P=20`，`inspect_signal_chain` formula_check ok=true。链驱动器 `rail_extend_chain` 首步摆位成功，
  30s 内未建成如实报 `build_timeout`（最近 roboport 43.7 格内但施工机器人全在矿区 200+ 格外，窗口不足）——
  第二步从新端点续跑待长超时复验；沙箱与测试 ghost 已清理。新增 `set_constant_combinator` 工具（2.1 sections API，
  坑 AA），`red_only` 改字符串键；pytest 66 passed。
  - 注：`handlers/logistics.lua` 仍悬空——Phase 5 再补最小版或从设计删除（顾问二选一）。

## Phase 5 — 接入与文档

- [x] opencode.json 换成唯一 server：factorio-llm-worker（不再配 factorio；16 工具握手实测）
- [x] 同步根目录 docs/06-progress.md 与 docs/05-assets.md；新坑按 AGENTS 纪律入 docs/03-pitfalls.md（坑 AA）

## 风险与对策

- ghost-only 冷启动：物流网无覆盖/材料不足时，Phase 2 先用存档副本、明说缺口，不硬摆。
- survey 大区：分块扫描 + meta.truncated 标志，超限截断并明说，不静默丢数据。
- 知识与实测冲突：以实测为准，只回写 knowledge/*.md；根 docs/03-pitfalls.md 是唯一权威。
- 2.1 坑（K/E/N/Q 等）：收敛进 common.lua，handler 不各写一遍；新坑按 AGENTS 纪律归档。

## 明确不做

- 不 fork / 不 import factorio-mcp；不做角色驱动（走路/挖矿/job 队列）——如未来需要，在本项目内从零补。
- 布局策略（靠右环线、死端 vs 环道）不硬编码进工具；知识文件只陈述机制后果。
- 不引入服务端 plan_id 状态；不做单个大 survey_area。
- Mod 分发默认仅本地 mods/ 手装，不上 Mod 门户。

## P0 — 规划器知识体系（顾问 2026-12-25 建议，见 docs/05-planner-knowledge.md）

- [x] 独立验证器 `src/factorio_llm_worker/validation.py`：纯函数、不 import planning；`evaluate_coverage` 按 tile（floor）重算空间覆盖率 + 矿量加权覆盖率，返回结构化 `CheckResult`（rule_id / phase / status PASS-FAIL-UNKNOWN / actual / required / evidence）；截断或无逐点数据 → UNKNOWN，绝不以残缺 list 当分母。
- [x] `plan_mine` 集成：新增 `resource_points` / `coverage_target=0.8` 参数（工具层从 survey payload 的 `list` + `meta.truncated` 传入），返回新增 `check_results`（保留原 `checks` 字符串兼容）；FAIL/UNKNOWN 追加进 warnings。
- [x] 真实场景回放：`tests/fixtures/scenario_iron_532.json`（live 抓取，315 点未截断）→ `tests/test_validation.py` 断言旧 edge-fill 方案被判 FAIL：空间覆盖率 24.8%（78/315）、加权 24.6%，远低于 0.8 目标——验证器不改生成器也能识别低质量方案并解释原因。pytest 78 passed。
- [ ] 下一步：P1 版本化事实层 + `describe_prototype`→FactResolver 管道；P2 多候选生成 + 评分（先枚举策略/参数搜索，不上 CP-SAT）。

## P1 — 版本化事实层（2026-12-25 落地）

- [x] `knowledge/facts.json`（L1）：9 条种子事实（钻机 footprint、express 吞吐/地下带距离、roboport 施工半径 55、cargo-wagon 容量、16 步方向编码），每条带 value/unit/scope/evidence/status/regression_test。
- [x] `src/factorio_llm_worker/facts.py`：`Fact` / `EnvironmentFingerprint`（major.minor 版本兼容）/ `load_facts` 校验 / `resolve_facts`（store 优先、probe 次之；PRESENT/ABSENT/UNSUPPORTED/ERROR/INCOMPLETE；版本不匹配或 status 不可用 → INCOMPLETE，绝不静默通过）。
- [x] `describe_prototype` 升级为输入管道：Lua 补 `selection_box` / `construction_radius` / `logistic_radius`；Python `facts_from_describe_prototype` 只把实际出现过的字段归一化为事实键；新工具 `probe_prototypes` 批量探测并返回 `facts` + 逐名 presence 报告。
- [x] `plan_mine` / `plan_station` 数值输入改为「显式参数 > facts > assumed 默认值」，返回 `assumptions` + `fact_summary` 并在有假设时告警——规划器现在能回答「这个方案依赖了多少未验证假设」。pytest 93 passed。
- [ ] 下一步：P2 多候选生成 + 确定性评分 + 建后反馈（先枚举策略/参数搜索，不上 CP-SAT）；P1 遗留：substation 供电半径、杆间距等尚无事实来源，仍为 assumed，待实测晋升。

## P2 — 多候选生成与确定性评分（2026-12-25 落地）

- [x] `src/factorio_llm_worker/candidates.py`：枚举 4 种布局策略（edge_fill / grid / dense_rows / packed，沿长边与行间步长不同），每个候选经独立验证器重算覆盖率；硬约束（覆盖率、输出格冲突、双干线吞吐）不可被高分抵消；无可行候选返回 `NO_FEASIBLE_PLAN`，证据不足（截断/无逐点数据）返回 `INSUFFICIENT_EVIDENCE`。
- [x] 确定性评分 `score_candidate`（覆盖率/加权/效率/吞吐惩罚，权重入参、可审计）；新工具 `plan_mine_candidates`。
- [x] 真实场景回放：iron-532 上 packed 覆盖率最高（76.2%）但 40 个输出格落入下一排钻机 → 硬约束判 infeasible；dense_rows（60.9% 覆盖、32 台）胜出；目标 0.8 时诚实返回 NO_FEASIBLE_PLAN。pytest 99 passed。
- [ ] 建后反馈闭环（Expected vs Actual 差异归因）仍待做：需实机施工记录与 plan 关联，依赖下一轮施工验收。


## P3 — 感知/发现重构（2026-12-25 落地，实机验收待重启）

用户四项拍板（2026-12-25）：① 默认开发锚点对应的完整自然矿体，向外延伸 5 格 halo（容纳不连续矿点/卫星矿体）；② 允许 agent 在公平可见范围内（战争迷雾门控）有预算地自动扩查；③ 按顾问推荐架构（感知编排器 + 世界模型 + 规划编译器，Generator/Validator/Scorer 三分离，保留底层 survey 与无状态 preview→apply）；④ 现有矿区全拆、做好后从零开始。

- [x] Lua：`common.lua` 增 tile/chunk 数学（半开 bbox、负坐标 floor 除法）、`is_chunk_charted`；`survey_resources` 增 `tile_bbox`；新增 `survey_resource_chunk`（只返回已探索 chunk 的资源点，未探索 chunk 只报告不扫描，战争迷雾不泄漏）；`describe_prototype` 改用 `prototypes.entity`（坑 AC-1），补 `collision_box`。
- [x] Python `spatial.py`：整数 tile + 半开区间统一、8/4 邻接连通分量、halo frontier、RLE 编解码；`discovery.py`：锚点 chunk 起步、按 frontier chunk 迭代扩查至 halo 环全观察（`COMPLETE`）或预算/战争迷雾耗尽（`BUDGET_EXHAUSTED` / `PARTIAL_VISIBILITY`），返回 `tile_bbox`、`build_region`（bbox+halo）、`nearby_components`、四分证据。
- [x] `mining_area` 与 footprint 拆开：验证器 `evaluate_coverage(mining_area=...)`、新 `count_ineffective_drills`、候选硬约束 `structural.drills_on_resource`；事实 `electric-mining-drill.mining_area=3` 标 `assumed`（坑 AC-2：原型不暴露 mining_area，待耗尽实验验证）。副作用：bbox 扫描式候选在稀疏矿体上全部因无效钻机判 infeasible——这是 P5 点驱动布局的动机，不是回归。
- [x] 新工具 `discover_resource_patch`（只回摘要，逐点数据不进 LLM）与 `plan_mine_at`（仅 discovery `COMPLETE` 才生成候选，否则 `INSUFFICIENT_EVIDENCE`）。pytest 120 passed。
- [x] 实机验收（2026-12-25，无头服务器，`worker-restart-latest` 备份，tick 33614114）：`package-mod` → 装 mods/ → 重启 → doctor → 只读 `discover_resource_patch(anchor={x:532,y:-85}, resource_name="iron-ore")` 期望 COMPLETE、tiles=892、tile_bbox 509,-107 → 554,-65（半开）→ 再跑 `plan_mine_at`。验收通过后才从零施工。
- [x] 实机验收结果：`discover_resource_patch(532,-85)` = COMPLETE、主矿体 862 格 + halo 内卫星矿体 30 格（Chebyshev 距 3，合计 892 与探针一致）、tile_bbox 509,-107 → 548,-65（半开）、build_region 504,-112 → 553,-60、8 chunk 全观察、0 未探索；`plan_mine_at` 候选四策略全部 infeasible（bbox 扫描式无效钻机 14~43、目标 0.8 时 NO_FEASIBLE_PLAN）——确认 P5 点驱动布局必要性；`describe_prototype` 实机 source=`prototypes.entity`、mining_area 不存在（坑 AC 实锤）。全程只读，未摆 ghost。
- [ ] 下一步：P4 世界模型证据门控 → P5 点驱动布局 → P6 供电/物流/运输联合 → P7 建后验收 → P8 工厂/铁路。

## P4 — 世界模型证据门控（2026-12-25 落地）

- [x] `src/factorio_llm_worker/world_model.py`：`evidence_gate`（仅 discovery COMPLETE + 四分证据全 true + visibility COMPLETE + 有 tile 才放行，否则 INSUFFICIENT_EVIDENCE 带 reasons）；`compile_mine_problem`（放行时才带逐点数据，显式声明 unknowns：halo 内邻近矿体、未探索 chunk、缺 terrain/infra survey）；`survey_evidence`（survey payload 截断/无逐点 list → 不放行）。
- [x] `plan_mine_at` 改走 `compile_mine_problem` 门控，拒绝时返回 gate + unknowns。实机：北矿 gate=ALLOWED、unknowns 正确声明卫星矿体与缺 survey。

## P5 — 点驱动布局（2026-12-25 落地）

- [x] `src/factorio_llm_worker/point_layout.py`：贪心集合覆盖直接按资源点布钻（mining_area 内无矿点绝不放、占地/输出格双向互斥、输出格唯一），7 个 tie-break 变体取 min(空间覆盖率, 加权覆盖率) 最优；`candidates.py` 新增 `point_greedy` 策略，bbox 扫描式四策略保留作对照。
- [x] 离线回放 iron-532：point_greedy 35 台、空间 83.8% / 加权 83.0%、0 无效钻机、0 输出冲突，目标 0.8 可行（bbox 扫描式全军覆没）。
- [x] 实机验收（2026-12-25，无头服务器 tick 33614142，全程只读）：北矿 point_greedy 91 台、覆盖 80.3% / 加权 80.6%、0 无效、0 冲突，`selected=point_greedy`；四种 bbox 策略均 infeasible。pytest 131 passed。
- [ ] 下一步：P6 供电/物流/运输联合（点驱动布局的 collector/trunk 走向、杆链与装车/车站联合规划）→ P7 建后验收 → P8 工厂/铁路。

## P6 — 供电/物流/运输联合规划（2026-12-25 落地）

- [x] `src/factorio_llm_worker/joint.py`：以选中候选（钻机/输出格）+ infra survey 为输入，联合算：供电（最近电源 ≤ 变电站半径 → 单变电站；否则杆链 + 每 4 格本地中杆网格，绝不压钻机占地/输出格）、物流（最近有电 roboport ≤ 施工半径 → covered；否则蛙跳链）、运输（一钻一收集带 + 沿长轴双干线双侧进料，干线对数按总产出/双干线容量缩放，末端 sink 箱+装车臂钩子）。材料汇总 + shortfalls + 假设记录。
- [x] 新工具 `plan_mine_joint`（dry_run）；流程：`plan_mine_at` 选候选 → `survey_infra` → `plan_mine_joint` → `build_plan_ghosts`。
- [x] 实机验收（2026-12-25，无头服务器，全程只读）：北矿 point_greedy（91 台）+ 真实 infra survey → 电源 4.3 格 → substation_radiation + 59 本地杆，roboport 23.3 格 → covered，91 收集带 + 2 干线，材料清单完整。pytest 138 passed。
- [ ] 下一步：P7 建后验收（Expected vs Actual 归因闭环）→ P8 工厂/铁路联合。

## P7 — 建后验收闭环（2026-12-25 落地）

- [x] Lua 只读巡检 `inspect_build`（handlers/perception.lua）：broad 扫描按 name 分类回读钻机（direction/electric_network_id/status/energy）、皮带（belt_neighbour_count）、杆/变电站、roboport、entity-ghost（ghost_name）与 other；逐字段 pcall 兜底。
- [x] Python 纯函数 `verify.py::verify_build`：候选 + joint 计划 vs 巡检结果逐项比对（钻机在位/方向/供电/工作状态、收集带、杆位、蛙跳 roboport、干线），输出结构化 CheckResult（rule_id / phase=Post-build / PASS-FAIL-UNKNOWN / expected-actual-evidence）；FAIL/UNKNOWN 按根因分类（fact/model/perception/generator/validator/snapshot/executor/runtime）；UNKNOWN 永不折算 PASS；生命周期 PLANNED→GHOST_PLACED→BUILT→FUNCTIONAL。
- [x] 新工具 `verify_mine_build`（只读）：先 `inspect_build` 再比对。pytest 144 passed。
- [x] 实机验收（2026-12-25，无头服务器 tick 33614161，全程只读）：旧矿区 500,-120→560,-50 巡检 83 台钻机全部 net=1、status∈{21,38}、493 皮带、52 杆、1 roboport（满电）；检出 18 个残留 ghost（big/medium pole、roboport）——executor 待清理 backlog。**待验证假设**：status 21 含义未定（与 1/38 同属工作类？），暂按 UNKNOWN 归 perception，不晋升规则。
- [ ] 下一步：P8 工厂/铁路联合；从零施工（用户清障存档确认后）时跑完整 plan→ghost→verify 闭环。

## P8 — 工厂/铁路联合规划（2026-12-25 落地）

- [x] `src/factorio_llm_worker/haul.py`：`plan_haul` 以 P6 joint 计划的 sink 为起点，联合算：铁路支线（到最近铁路入口的直线距离 → 段数/信号数，axis 由铁路方向推导；几何执行仍走 `rail_extend_chain`）、装车站（复用 `plan_station`：逐节装车臂+独立供料、信号链；阈值默认=一整列车容量）、sink→首节供料箱的 L 形进料带、站区供电判定（变电站半径内/需杆链）、材料汇总。死端站单机车不可倒车警告。
- [x] 新工具 `plan_haul`（dry_run）。pytest 148 passed。
- [x] 实机验收（2026-12-25，无头服务器，全程只读 dry-run）：真实 `survey_infra`（最近铁路 22.5 格、方向 4 → axis x；电源 4.5 格）→ 支线 17 段 + 1 信号、阈值 4000（2 车厢）、进料带 47 条、材料清单完整。
- [ ] 下一步：从零施工完整闭环（discover → plan_mine_at → plan_mine_joint → plan_haul → 全量 ghost → verify_mine_build），待用户确认清障存档后开工。
