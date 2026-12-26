# 知识注入设计

> 最后更新：2026-12-24（survey 拆三件、knowledge/manifest.json 与 Resources 注册、靠右通行标注为项目约定）

知识不写进工具的 if 分支，而是以三种可检索、可版本化、可纠错的形式存在。

## 三种形态

| 形态 | 载体 | 例子 | 谁消费 |
|---|---|---|---|
| 事实（live） | survey / inspect 工具返回结构化数据 | 矿区 bbox 与余量、最近铁路端点、最近有电 roboport 的距离、电网 id | agent 直接读 |
| 规则（static） | knowledge/*.md，MCP Resource 暴露 | 钻机只输出一格、地下带 express 距离 9、车站停车偏移 -2~-3 | agent 规划前先读 |
| 计算器（pure） | 规划工具 dry_run（Python 纯函数） | plan_mine：给矿区形状+基础设施距离，返回干线/钻机/杆链的候选步骤、材料清单、检查项 | agent 采纳/修改后执行 |

规则层注册：knowledge/manifest.json（topic -> 文件、适用版本、来源坑号），
resources.py 按 manifest 注册并做存在性校验；缺文件时测试失败，不静默漏报。

## 边界：什么不进知识

- 布局策略（靠右环线、双向编组、死端 vs 环道）：这是人的偏好与现场判断。知识文件只陈述
  机制后果（单机车进死端出不来），不规定选哪条路。rails.md 的「靠右通行」标注为本项目约定，不是引擎事实。
- 瞬时状态（箱子当前存量、列车此刻位置）：属于 live 事实，写进静态知识会过期。
- 未经实测的数值（吞吐、尺寸、半径）：先查原型（describe_prototype 类工具）或游戏内实测，
  标注来源；知识文件里写「实测（2.1.28）」或「查原型」，不写裸数字。

## 使用纪律（写给 agent）

1. 规划前：survey_terrain + survey_resources + survey_infra -> 读与任务相关的 knowledge/*（开矿读 mining+belts+power+logistics+rails+station）。
2. 规划时：先 dry_run（plan_* / build_plan_ghosts），检查材料、覆盖半径、可摆性，再执行。
3. 执行后：逐项验证（配对/端点/信号），验证失败先查知识文件对应「常见陷阱」，再改。
4. 发现知识文件与实测不符：以实测为准，并把纠正回写知识文件（这是知识库的唯一更新入口）。

## 知识文件索引

- knowledge/mining.md — 矿区形状、填矿机、输出格
- knowledge/belts.md — 双道、地下带、双侧进料与负载均衡
- knowledge/power.md — 杆链、变电站辐射、供电半径
- knowledge/logistics.md — 物流网络、roboport 覆盖与蛙跳
- knowledge/rails.md — 端点模型、贪心延伸、靠右（项目约定）与死端
- knowledge/station.md — 装车覆盖、信号链（C2/C1）、限车

