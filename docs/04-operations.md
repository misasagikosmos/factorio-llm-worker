# 运维：服务器、mod 安装与重启

> 最后更新：2026-12-24（无头服务器 `--start-server` + 自主重启脚本 `tools/restart_game.py` 实测通过）

## 关键事实

- **单机模式永远不开 RCON**（官方限制，不是 bug）。必须以多人游戏方式启动：
  菜单「多人游戏 → 托管」或 `--start-server` 无头服务器。
- 本项目默认跑**无头服务器**（headless `--start-server`），不依赖 GUI 客户端。
  启停、存档、doctor 全部自动化（见下文 `tools/restart_game.py`）。
- RCON 只绑回环 `127.0.0.1:27015`。密码通过环境变量 `FACTORIO_RCON_PASSWORD`
  传入（现状密码见 `../docs/01-project.md`，不写进本仓库代码/文档）。
  其他配置：`FACTORIO_RCON_HOST` / `FACTORIO_RCON_PORT`（`src/factorio_llm_worker/config.py` 单一来源）。
- Factorio 安装：Steam 版 2.1.28 + Space Age，macOS 路径
  `~/Library/Application Support/Steam/steamapps/common/Factorio/factorio.app/Contents/MacOS/factorio`；
  存档目录 `~/Library/Application Support/factorio/saves/`，mod 目录
  `~/Library/Application Support/factorio/mods/`。`FACTORIO_BIN` / `FACTORIO_SAVE_DIR`
  可覆盖默认值（`tools/restart_game.py`）。

## 菜单托管 vs 无头服务器：RCON 配置来源不同（关键经验）

- 菜单托管读 `~/Library/Application Support/factorio/config/config.ini` 的
  `local-rcon-socket` / `local-rcon-password`，所以菜单里能直接连上。
- `--start-server` **不读 config.ini 的 local-rcon-* 项**：必须显式传
  `--rcon-bind 127.0.0.1:27015 --rcon-password <pwd>`，否则 RCON 根本不打开，
  doctor 会一直报连接失败。曾因此误判为「服务器没起来」，实际是参数缺失。

## 安装/更新 mod

```bash
cd factorio-llm-worker
UV_CACHE_DIR=/tmp/uv-cache uv run --project factorio-llm-worker factorio-llm-worker package-mod
cp dist/factorio-llm-worker_0.1.0.zip ~/Library/Application\ Support/factorio/mods/
```

- `package-mod` 把 `mod/factorio-llm-worker/` 打成
  `factorio-llm-worker_<version>.zip`（内含同名顶层目录），放进 mods 目录后
  `mod-list.json` 里 `factorio-llm-worker` 保持 `enabled: true`。
- **改 Lua 必须重启服务器**（或在菜单里重载）才生效；只改 Python 工具则重启 MCP 进程即可。
- 验证：`FACTORIO_RCON_PASSWORD=... uv run factorio-llm-worker doctor`
  应输出 `doctor: OK - mod 0.1.0, Factorio 2.1.28, tick ...`。

## 自主重启（`tools/restart_game.py`）

流程（全部自动，不需要人开游戏）：

1. RCON `/save worker-restart-latest` 备份当前进度（回复须含 `Saving map` 才算成功）。
2. SIGTERM 终止所有 `factorio` 进程（最多等 30s）。
3. 以 `factorio --start-server <backup.zip> --rcon-bind 127.0.0.1:27015 --rcon-password <pwd>`
   detached 启动，日志写 `~/Library/Application Support/factorio/factorio-server-restart.log`。
4. 轮询 mod 的 `ping`（最多 180s），版本门控（protocol >= 1、Factorio 2.1.*）通过即报 OK。

```bash
export FACTORIO_RCON_PASSWORD=$(grep -m1 'RCON 密码' ../docs/01-project.md | sed 's/.*`\([^`]*\)`.*/\1/')
UV_CACHE_DIR=/tmp/uv-cache uv run --project factorio-llm-worker python tools/restart_game.py
```

- 无游戏在运行时脚本跳过 `/save`，直接用已有的
  `saves/worker-restart-latest.zip` 启动（备份不存在则报错退出）。
- 权限：`pgrep`/`pkill`、写 Application Support、启动 Factorio 均需 escalated 执行
  （macOS 沙箱内 `pgrep` 报 `sysmon request failed`）。
- 当前备份：`saves/worker-restart-latest.zip`（另有 `worker-restart-probe.zip` 备查）。

## 排查清单

| 症状 | 先查 |
|---|---|
| doctor 连接失败 / 空回包 | 游戏是否在跑；是否用 `--start-server` 显式传了 `--rcon-bind`/`--rcon-password`；密码环境变量是否导出 |
| RCON 能连但报 mod 未安装 | mods 目录 zip 是否为最新打包；`mod-list.json` 是否 `enabled`；改过 Lua 后是否已重启 |
| 重启后 tick 回退 | `/save` 是否成功（须见 `Saving map`）；是否误用了旧备份文件 |
| 27015 端口被占用 | 残留 factorio 进程未退（SIGTERM 后等 30s 超时即报错，不硬杀） |

## 一次性 Lua 探索

绕过 MCP 工具层直连 RCON 的兜底：`../tools/rcon_lua.py`（用法见 `../docs/05-assets.md`）。
只用于探索/清理（如删测试 ghost），正式操作走 MCP 工具。清理测试 ghost 时按区域
`find_entities_filtered` + `e.mine()`，只删 `entity-ghost`，别误删真实建筑。
