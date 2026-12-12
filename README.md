# Cateye Connect 桌面客户端

Cateye Connect 的 Windows 本地端程序，通过一条 WebSocket / WSS 连接与 MaiBot 插件端交换 API 请求、响应和事件。桌面端仅提供固定能力（屏幕截图、本机控制台、开机自启动、进程守护）与声明式回环接口转发，业务逻辑统一放在 MaiBot 插件侧；Coopanion 继续使用原有 World 联动。

- **配套 MaiBot 插件端仓库**：[cateye_connect_all-in-one_on_maibot](https://github.com/cateyemizuki/cateye_connect_all-in-one_on_maibot)（插件 ID：`cateye.connect-hub`）
- **本仓库（本地桌面端）**：[cateye_connect_all-in-one](https://github.com/cateyemizuki/cateye_connect_all-in-one)

## 安装与启动

1. 先在 MaiBot 中安装并启用配套插件 [cateye_connect_all-in-one_on_maibot](https://github.com/cateyemizuki/cateye_connect_all-in-one_on_maibot)，在插件配置里设置唯一的 `connection.ws_token`，确认监听地址、端口（默认 `8765`）及 WSS 开关。
2. 在 Windows 安装 Python 3.11 或更高版本，运行根目录的 `启动客户端.cmd`。首次启动会自动创建 `.venv` 环境并生成 `config.json`，控制台窗口会输出本机控制台的初始登录密码（也会保存在本目录 `config.json` 中）。
3. 打开本机控制台 `http://127.0.0.1:8766`，粘贴完整 Hub 地址或选择 `WSS` / `WS` 后填写主机与端口，再填入连接令牌。如使用私有 CA 签发的 WSS 证书，在“证书与登录”中选择本机 CA 文件路径。保存后即自动连接。
   - 本客户端直连 Hub 自身的连接端口与令牌，不需要 MaiBot 宿主管理密码。
4. 在 MaiBot WebUI 侧栏打开“统一连接”页面即可远程查看运行状态与日志，并调整开机自启动、进程守护、心跳间隔、重试等待、鉴权超时和截图上限（跨机器远程管理需使用经过证书校验的 WSS，或本机回环连接）。
5. 安全性约定：
   - 本机登录后可点击“显示”查看连接令牌，15 秒后自动重新隐藏；控制台密码和接口密钥仅显示占位符，留空保存会保留原值。
   - 连接地址、证书、本机控制台设置和 World 接口配置在 MaiBot 侧灰显只读，配置同步仅传递令牌、登录密码与接口凭据的长度，不传输明文。
   - 更改控制台密码后需重新登录；控制台监听地址、端口、启用状态与本机接口改动在下次启动时生效。若关闭了本机控制台，将 `config.json` 中的 `webui.enabled` 改回 `true` 并重启客户端即可恢复。

## 声明式本机接口与迁移

- 程序不再扫描旧版 `plugins` 目录，也无需安装双端业务插件；截图能力已内置，聊天权限与模糊策略由 MaiBot 插件侧控制。
- 从旧版本升级时，保留本目录的 `config.json` 和 `transport/` 目录即可；旧版的远程配置和截图开关会在升级时自动清理（两项现已固定开启）。
- 如需转发本机服务（例如生活联动或 Coopanion World），可参考 `endpoints.example.json` 复制需要的条目到 `endpoints.json`（JSON 数组），填入本机凭据后重启客户端；也可在本机控制台的“本机接口设置”中直接新增、修改或移除（下次启动生效）。无需转发时可省略 `endpoints.json`：
  - `life`：使用原生活联动端口 `8769` 与 `access_token`。
  - `desktop`：使用接管端口 `8770`、`access_token`、`shared_key` 与本机 World 控制台端口 `console_port`（默认 `17788`）。
- 每项独立使用本机 Bearer 令牌，且仅绑定回环地址；只有本机配置文件决定允许调用的路径。切勿将 `config.json`、`endpoints.json`、备份文件、私钥或日志提交到仓库。

## 心跳、守护与故障排查

客户端默认每 15 秒发送一次 WebSocket Ping，等待 12 秒无响应则主动断开并重连；Hub 端亦独立检查心跳。令牌错误会暂停重试，本机控制台保持可用。

进程守护默认开启：工作进程异常退出后按 2、4、8 秒指数退避自动拉起（上限 60 秒），记录在 `watchdog.log`；正常 `Ctrl+C`、端口冲突或关闭终端不会反复拉起。关闭进程守护不影响网络断线自动重连。Windows 登录自启动沿用原有启动菜单快捷方式，两端均可开关。

| 运行日志 | 排查建议 |
| --- | --- |
| 域名解析失败 | 核对主机名与 DNS 配置。 |
| 目标拒绝连接 | 核对 Hub 端口、监听地址与 MaiBot 端启动日志。 |
| 连接超时 | 检查路由、端口转发与防火墙（超时本身不能证明端口关闭）。 |
| TLS 或 WebSocket 握手失败 | 确认 `ws`/`wss` 协议匹配、证书域名与信任链有效，反向代理已启用 WebSocket 升级。 |
| 令牌不匹配 | 服务已收到连接，对齐两端 `ws_token` 后保存，或在服务端修正后点击“立即重连”。 |

## 开发与文档

- [连接协议 v2](docs/protocol-v2.md)
- [桌面 API 与 MaiBot 插件接入](docs/dev-maibot-plugin.md)
- [版本变更记录](CHANGELOG.md)
- **WebUI 页面同步**：本机页面位于 `framework/webui/static/index.html`，与 MaiBot 插件端共用同一套自包含 HTML 源码。当本地端与插件端仓库同级放置时，运行 `python dev_tests/sync_panel.py` 即可生成供插件端加载的 `webui/index.html`（也支持 `--dest <路径>` 指定输出文件）。
- **回归测试**：本地端测试脚本位于 `dev_tests/`（联调测试默认查找同级兄弟目录 `../cateye_connect_all-in-one_on_maibot`）。
