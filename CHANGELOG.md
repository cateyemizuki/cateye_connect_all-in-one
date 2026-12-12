# Changelog

## 2.1.0 (2026-12-13)

- **仓库拆分**：将原统一连接仓库拆分为本地端与插件端独立维护。本仓库（[cateye_connect_all-in-one](https://github.com/cateyemizuki/cateye_connect_all-in-one)）专职维护 Windows 桌面客户端；MaiBot 插件端独立迁至 [cateye_connect_all-in-one_on_maibot](https://github.com/cateyemizuki/cateye_connect_all-in-one_on_maibot)。
- **双端统一 WebUI 布局**：本机控制台与 MaiBot 自定义“统一连接”页共用同一套分组、字段与运行日志视图。
- **权限与安全收敛**：
  - 远程配置与屏幕截图改为固定开启，移除旧版冗余开关。
  - 开机自启动与进程守护支持在两端控制台直接切换。
  - 连接地址、证书、本机控制台配置及 World 接口在 MaiBot 侧灰显只读，配置同步仅传递凭据长度不传输明文。
  - 本机控制台连接令牌默认掩码显示，点击显示后 15 秒自动隐藏。
- **架构简化**：移除旧版双端业务插件加载机制，内置屏幕截图与声明式回环接口绑定（`endpoints.json`），支持在控制台管理 World / 本机接口配置。
- **连接稳定性**：加入 WebSocket Ping/Pong 心跳探测、指数退避进程守护（`watchdog.log`）以及明确的连接中断诊断文案。
