# 连接协议 v2

> 协议两端实现：本地桌面端 [cateye_connect_all-in-one](https://github.com/cateyemizuki/cateye_connect_all-in-one) · MaiBot 插件端 [cateye_connect_all-in-one_on_maibot](https://github.com/cateyemizuki/cateye_connect_all-in-one_on_maibot)

使用 UTF-8 JSON 文本帧，每个 Hub 同时接纳一台已认证电脑。保留协议版本 2，registry 沿用 plugins 数组字段。新客户端用 desktop.api 条目列出能力名称。

| 方向 | type | 数据 |
| --- | --- | --- |
| 电脑到 Hub | auth | token、version、client、plugins |
| Hub 到电脑 | auth_ok 或 auth_error | 握手结果，成功时含 max_frame_mb |
| Hub 到电脑 | request | call_id、command、args、user_id |
| 电脑到 Hub | response | call_id、result、error、可选 data |
| 电脑到 Hub | event | event、data |

同一连接上的请求以 call_id 配对。断线时结束尚未完成的请求并回调错误，避免自动重放有副作用的操作。心跳使用 WebSocket Ping/Pong 控制帧，不占用命令队列。

配置读取返回经过筛选的 settings 和 status，更新必须携带读取到的 revision 及 patch。允许四个有范围限制的整数和两个布尔开关 autostart、watchdog。写入后 revision 更新，旧修订号被拒绝。地址、证书路径、本机控制台与接口配置以只读形式展示，密钥和密码仅发送长度。桌面端和 Hub 均限制更新字段。

截图按实际序列化大小限制，result 保留主屏兼容副本，data.screens 包含各屏详情。以客户端和 Hub 两端上限的较小值为准。
