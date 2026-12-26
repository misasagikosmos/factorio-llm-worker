# 设计：factorio-llm-worker

> 最后更新：2026-12-24（顾问评审通过：拆包结构、survey 三件套、无状态写模型、版本门控；五项决定全部按推荐执行，见 02-roadmap.md 的决定记录）

## 1. 架构

自研三件套：Python MCP 服务器（官方 MCP SDK）+ 自研 Source-RCON 客户端 + 自研游戏内 mod。
factorio-mcp 仓库仅作资料参考（docs/03 坑记录、tools/mine_upgrade 已验证脚本），运行时零依赖。

    OpenCode (MCP client)
       | stdio
       v
    factorio_llm_worker Python (src/factorio_llm_worker/)
       | /silent-command remote.call("factorio_llm_worker","rpc","<method>","<params_json>")
       v
    mod: factorio-llm-worker (mod/factorio-llm-worker/)
       | control.lua -> scripts/dispatch.lua (handler 表 + pcall + rcon.print JSON 信封)
       v
    游戏 Lua API（2.1.28 + Space Age）

- dispatch：handler 表 + pcall + rcon.print(helpers.table_to_json(...))。不绑定角色/会话；
  每个工具显式接收 surface（默认 nauvis），写操作默认 dry_run 预览。
- RCON 客户端（rcon.py）：按 Source RCON 协议从零实现——小端 size|id|type|body、
  鉴权等待 AUTH_RESPONSE（容忍前置空包、id=-1 判失败）、按 id 匹配响应、串行发送不流水线。
- Bridge（bridge.py）：唯一知道线协议形状的地方（命令构造、Lua 字符串转义、信封解析）。
- 知识层：knowledge/*.md 经 MCP Resources 暴露；规划计算器是纯函数（dry_run），见 §3。

### 1.1 目标结构（Phase 1a 落地）

顾问评审（2026-12-24，只读评审）后定的分层：事实层（Lua）与编排层（Python）边界焊死，
先拆结构再填功能。Phase 0 的单文件 tools.py 与 cli.py/server.py 重复的 make_* 在 Phase 1a
收敛，不在单文件上直接堆 survey 工具。

Python 侧目标布局：

    src/factorio_llm_worker/
      config.py            # RCON 配置单一来源
      rcon.py / bridge.py  # 不动
      tools/
        __init__.py        # register_all(app, bridge)
        common.py          # 输出信封、dry_run 约定、错误映射、版本门控（MIN_PROTOCOL）
        perception.py      # survey_* / describe_prototype / inspect_*
        placement.py       # place_ghost_checked / build_plan_ghosts
        planning.py        # plan_mine / plan_station（纯 Python 计算器，吃 survey JSON）
        station.py         # configure_station_chain / wire_connect / set_trains_limit
        rails.py           # rail_extend_greedy
      resources.py         # knowledge/*.md -> MCP Resources（按 manifest 注册 + 完整性校验）
      server.py            # 只做 build_app

Lua 侧（control.lua 只注册，领域 handler 分文件）：

    mod/factorio-llm-worker/scripts/
      dispatch.lua            # 不动：handler 表 + pcall + JSON 信封
      common.lua              # surface 解析、逐段 safe()、broad 扫描+按 name 手筛、
                              # can_place 双重校验（ok and res==true）、JSON 安全序列化
      handlers/perception.lua # survey_terrain / survey_resources / survey_infra
      handlers/placement.lua  # ghost 摆放 + 落位回读
      handlers/rails.lua      # 端点贪心（get_rail_end / get_rail_extensions）
      handlers/station.lua    # 组合器整表写、点号 connect_to、trains_limit
      handlers/logistics.lua  # 网络库存、roboport 覆盖

common.lua 是防重犯的核心：坑 K（type 过滤静默失效）、坑 E（逐段 pcall）、
坑 Q（连接器语义）收敛到这里，而不是每个 handler 各写一遍。

分工铁律：Lua 只做游戏内事实读写；Python 做规划计算（可单测、版本可控）；
Python 不拼 Lua 姿势，Lua 不做布局决策。

### 1.2 版本门控

- ping 返回的 protocol_version / factorio_version 是门控依据：doctor 断言
  protocol >= 1 且 Factorio 2.1；tools/common.py 统一在 bridge.call 前检查
  工具声明的 MIN_PROTOCOL，不满足时明确拒绝，绝不半截执行。

## 2. 工具分类

### 2.1 勘测（Perception）——先勘测，后规划

原单个 survey_area 已拆为三件（2026-12-24 决定）：单次大扫描会撞 RCON 命令长度
上限（坑 N，约 2.5KB）与异常读数问题，正是 ../tools/mine_upgrade/survey_*.lua
当年拆 A/B/C 的原因。每件都带 meta: {surface, area, tick, truncated, limits}；
超限就截断并明说，不静默丢数据。

| 工具 | 返回 |
|---|---|
| survey_terrain | 地形（水/悬崖/树/岩石）与障碍实体 |
| survey_resources | 矿区形状（bbox、余量、富集度） |
| survey_infra | 最近铁路端点、最近电网（network id）、最近有电 roboport 与物流网络材料存量 |
| describe_prototype | 原型事实（耗电、吞吐、max_distance、mining area、方向语义）——数值不硬编码，先查原型 |
| inspect_*（signal_chain / combinator / belt_lane / rail_endpoints） | 现有设施的链级读数 |

### 2.2 基础操作（Placement）——ghost 优先

- place_ghost_checked：can_place 双重校验（ok and res==true）+ 落位回读（.5 坐标约定）。
- build_plan_ghosts：dry_run -> 批量摆 ghost，返回逐项可摆性与材料清单。
- 方向语义一律查原型（pickup_position / insert_position），不凭记忆。
- 写操作三件套：预检 -> 写 -> 回读验证（只信 is_connected_to；配置回读 parameters）。

写模型（2026-12-24 决定）：无状态 + 幂等重放。不引入服务端 plan_id 状态
（进程重启即丢）。preview_* / dry_run=true 返回逐项可摆性 + 材料清单；
apply 接收同一份 items 列表，按 (name, position, direction) 幂等摆放——
已存在则跳过并报告；返回「预检 -> 写入 -> 回读验证」三段证据，验证失败逐项标红。
与 ../tools/mine_upgrade/ 的 phase*_*.lua 经验兼容，且可复现。

### 2.3 规划计算器（Planning）——dry_run，不自动执行

- plan_mine：输入 survey_* 结果 -> 钻机填法、双干线布局、通电/通网/通车路径、材料清单、检查项。
- plan_station：装车臂逐节覆盖 + 信号链参数（阈值入参）。
- 规划结果是「候选方案 + 理由」，agent 结合 knowledge/ 修改后才执行。
- 规划计算器放 Python（纯函数，可单测），不放 Lua（2026-12-24 决定）。

### 2.4 复合执行（v0.3）

- rail_extend_greedy：端点贪心延伸（get_rail_extensions），逐段摆 ghost、验端点互补。
- configure_station_chain：箱链 -> C2（矿石+1 -> signal-0）-> C1（除以阈值 -> signal-P）-> 车站，末端验 stop.get_signals(circuit_red)。
- configure_combinator / wire_connect / set_trains_limit / patch_train_schedule：见 §2.2 的验证规则。

## 3. 知识注入

三种形态（事实 / 规则 / 计算器），边界与使用纪律见 docs/03-knowledge.md：

1. 事实：survey/inspect 返回结构化 live 数据。
2. 规则：knowledge/*.md（mining / belts / power / logistics / rails / station），按 knowledge/manifest.json（topic -> 文件、适用版本、来源坑号）经 MCP Resources 暴露；resources.py 做存在性校验。标注适用版本 2.1.28。
3. 计算器：plan_* 纯函数 dry_run。

知识文件只陈述机制与实测后果，不规定布局策略（靠右环线、死端 vs 环道由人/agent 拍板）。
其中 rails.md 的「靠右通行」须标注为本项目约定，不是引擎事实。

## 4. 借鉴来源（不凭记忆重写）

- Solevaral/claude-for-factorio circuits.lua / trains.lua：电路条件、组合器、车站控制的工具抽象（2.0，需按 2.1 坑移植）。
- nicognaW/factorio-mcp：只读巡检工具面参考（circuit_signals / power_networks）。
- Tsyklop/factorio-llm-use：ghost 计划（preview -> apply_plan(mode=ghosts)）模式。
- 已验证脚本：../tools/mine_upgrade/ 的 survey_*.lua、probe_st3_chain.lua、trains_v2.lua、hub_config_fixed.lua——handler 从这些脚本搬运，不是重写。

## 5. 约束

- 目标版本：Factorio 2.1.28 + Space Age；mod info.json 声明 factorio_version: 2.1。
- RCON 密码等敏感信息只走环境变量，不进仓库（FACTORIO_RCON_* 约定）。
- 每个写工具必须有 dry_run；破坏性操作前快照、后复核。
- 测试：Python 侧 pytest（RCON 编解码、bridge 信封/命令、工具注册/schema、Resources manifest 完整性）；Lua 侧用 lupa 跑 common.lua 纯函数（距离、bbox、can_place 判定、JSON 序列化），handler 用 fake game/surface 注入。

