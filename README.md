# factorio-llm-worker

游戏级 MCP，**从零自研**：Python MCP 服务器 + 游戏内 Lua mod + 自研 RCON 客户端。
不 fork、不复用 `factorio-mcp` 的任何代码——那个仓库只作为资料参考（坑记录、已验证脚本）。

## 定位：两根支柱

1. **封装基础游戏操作**：勘测、摆 ghost、铺皮带/钻机/电网/物流网、轨道延伸、车站配置——
   模型只说游戏概念（坐标、站名、阈值），Lua 姿势和坑（点号 `connect_to`、整表写 `parameters`）由工具强制执行。
2. **注入游戏知识**：工具先把事实结构化返回（地形/障碍、矿区形状、最近的铁路/电/物流网），
   再通过知识资源（`knowledge/`）和规划计算器（dry_run 布局建议）注入开矿经验。
   **规划判断仍由 agent 结合知识做**，工具不替它做布局决策。

典型工作流——「去开一座新矿」：

```
勘测 survey_terrain + survey_resources + survey_infra → 读 knowledge/mining + rails + power + logistics
→ 规划：通车（轨道贪心延伸）/ 通电（杆链或变电站辐射）/ 通网（roboport 蛙跳）
→ 填矿机 + 双干线皮带（双侧进料、负载均衡）→ 车站（装车臂覆盖 + 信号链）
→ 逐项验证（皮带配对 / 轨道端点 / 信号 P）
```

> 状态：**Phase 0~5 已落地（2026-12-24）**：勘测/摆放/规划/复合执行全部实机验收，`opencode.json` 已换为唯一 server（见 docs/02-roadmap.md）。

## 非目标

- 不做布局决策的硬编码（环线方向、死端处理由人/agent 拍板，工具给事实与 dry_run 方案）；
- 不做任意 Lua 执行工具（保留 `../tools/rcon_lua.py` 作一次性探索兜底）；
- 不做角色驱动（走路/挖矿/job 队列）——未来如需，在本项目内从零补。

## 原则（来自 ../docs/03-pitfalls.md 与 ../docs/04-agent-errors.md）

1. **先勘测，后规划**：没读地形/障碍/矿区形状/最近基础设施之前，不许摆建筑。
2. **游戏级概念入参**：阈值、信号、颜色网络、站名——不是 Lua 姿势。
3. **写操作三件套**：预检（`can_place` 必须 `ok and res==true`）→ 写 → 回读验证。
4. **参数化，不硬编码**：960 阈值、站坐标等一律入参；吞吐/尺寸类参数先查原型再信。
5. **版本门控**：mod 版本不够时拒绝调用；知识文件标注适用版本（当前 2.1.28）。

## 快速开始（Phase 0）

```bash
cd factorio-llm-worker
uv sync
uv run factorio-llm-worker package-mod          # 生成 dist/factorio-llm-worker_0.1.0.zip
uv run pytest                                    # RCON/bridge 单测
# 把 zip 放入 ~/Library/Application Support/factorio/mods/，启用 mod，
# 以「多人游戏 → 托管」启动（单机不开 RCON）：
FACTORIO_RCON_PASSWORD=... uv run factorio-llm-worker doctor
FACTORIO_RCON_PASSWORD=... uv run factorio-llm-worker serve   # stdio MCP
```

## 文档

- [docs/01-design.md](docs/01-design.md) — 架构、工具分类、知识注入设计
- [docs/02-roadmap.md](docs/02-roadmap.md) — 分期计划与验收标准
- [docs/03-knowledge.md](docs/03-knowledge.md) — 知识注入：事实/启发式/策略的边界
- [docs/04-operations.md](docs/04-operations.md) — 服务器运维：无头启动、mod 安装、自主重启与排查
- [knowledge/](knowledge/) — 可检索的游戏知识（mining / belts / power / logistics / rails / station）
