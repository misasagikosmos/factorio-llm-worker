# 知识：物流网络（logistics）

> 适用：Factorio 2.1.28 + Space Age。

## 机制事实

- 物流网络**不跨网取料**：先确认目标在哪个网络（`force.logistic_networks[surface]`），
  机器人只在自己网络内取料。扫物理箱子判「没料」是错的——网络库存含虚拟/在途/预留。
- 读网络库存：`net.get_item_count(name)`；不要用不存在的 `force.get_item_count`。
- ghost 能不能建取决于三件事：有电 roboport 覆盖内 + 机器人 + 网络内有材料。
  本地箱扫 = 0 不代表建不了（网络按需配送）。
- roboport 施工半径实测 ≥ 45 格（25/35/45 三档 ghost 全建成）；规划按 45 保守取值。
- 拆 ghost 不产生僵尸任务；但拆带电基础设施会连锁失电（见 power.md）。

## 规划规则

1. 勘测：最近有电 roboport 的距离、机器人数量、网络内目标材料存量。
2. 覆盖墙外施工用「蛙跳」：先在覆盖内建新 roboport，再以它为中心逐级点亮外圈 ghost。
3. ghost 摆完逐个验：`can_place`（`ok and res==true`）+ 落位回读（.5 坐标约定），
   机器人蹲 ghost 不建 = 先怀疑占位，不是催料。

## 验证

- 网络库存变化、机器人活跃数、ghost 逐个消失（建成）或按优先级排队。
