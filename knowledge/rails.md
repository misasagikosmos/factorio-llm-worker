# 知识：铁路（rails）

> 适用：Factorio 2.1.28 + Space Age。

## 机制事实

- 轨道连接看**端点**，不看 tile 占格：`get_rail_end(0|1).location` 的 position 重合且
  切线 direction 相反（t 与 t+8）才算接上。`can_place` 在已有轨道上返回 true，摆放验证只能靠端点 API。
- 贪心建造：`get_rail_extensions("rail")` 返回游戏侧合法的下一步 {name, position, direction}，
  逐段问游戏要，不要手推方向（手推必错）。
- 实体名：`straight-rail` / `curved-rail-a` / `curved-rail-b`；物品只有 `rail`。
- 单机车进死端出不来（auto 不能倒车）；死端站必须双向编组或环线。
- 靠右通行（本项目约定）：双车道靠右行驶，单向段各自成块，信号按单向装。

## 规划规则

1. 勘测最近铁路：最近端点位置/方向、现有干线顶节点、湖/岩/皮带列的障碍带。
2. 延伸一律贪心：从端点出发，每步 `get_rail_extensions` → 摆 ghost → 验端点互补。
3. 回程接入先确认：矿区段无南下平行线时，不要假设能「南下接入干线」——先指路再施工。

## 验证

- 全链端点总验（逐段切线互补）+ `request_train_path` 实弹寻路，再放行限车。
