# 知识：车站（station）

> 适用：Factorio 2.1.28 + Space Age。

## 机制事实

- 停车偏移：机车中心 ≈ 车站 x − 2~−3；车厢间距约 7 格。装车臂要按实测车厢位逐节覆盖，
  漏一节 = 该节装不上。
- 车厢容量实测 2000（本存档 1 机车 + 2 车厢 = 4000）。
- 列车上限是实体属性 `trains_limit`（数字 RW，nil = 无限制）；电路限车开启时会覆盖它。
- 信号链标准模式：箱链 → C2（矿石 +1 → signal-0）→ C1（÷阈值 → signal-P）→ 车站
  （`set_priority=true` + `priority_signal=signal-P`）。阈值（如 960）是入参，不是常量。
- 组合器配置实锤 = `get_control_behavior().parameters`（整表写）；常量组合器 2.1 无 parameters/signals，改用
  logistic sections：`add_section()` + `set_slot(i, {value={type,name,quality='normal'}, min=count, max=count})`
  （min 非零必填 quality；只有 2 个连接器：1=红、2=绿）；通电后组合器不自动重算，整表重写一次才输出；`circuit_*` 是输入侧线网段，
  输出在 `combinator_output_*`，信号读到 nil = 输出为 0（正常）。
- 箱链用星形拓扑（各箱直连 C2 连接器 1）可跨铁轨行；C2/C1 设红线 only 防双计。

## 负载均衡规划规则

0. 进料箱用 **steel-chest**（被动缓冲，非物流网络箱）：皮带 → 钢箱 → 插座 → 车厢。不要用 storage-chest / 物流箱指望机器人取料。
1. 装车臂按车厢位逐节布：每节至少一个装车臂命中，且每节有独立供料（箱 + 进箱臂 + 供料带）。
2. 信号阈值按目标批次定：阈值 = 一批车想装的量，P ≥ 1 时才有优先级，库存 < 阈值时 P 缺席是自平衡。
3. 改名/改排班前快照 name+limit，改后扫 stale=0，保留 `wait_conditions`。

## 验证

- 链级体检：箱线 → C2 in/out → C1 in/out → 车站端一次读全；公式验 `P = floor((ore+1)/阈值)`。
- 试停验装载：逐节读车厢位，缺节按配方补装载单元。
