# 使用桌面 API

> 相关仓库：本地桌面端 [cateye_connect_all-in-one](https://github.com/cateyemizuki/cateye_connect_all-in-one) · MaiBot 插件端 [cateye_connect_all-in-one_on_maibot](https://github.com/cateyemizuki/cateye_connect_all-in-one_on_maibot)

在 MaiBot 插件中声明 api.call 能力，依赖 cateye.connect-hub。先查询已连接电脑，按需调用能力。

```python
status = await self.ctx.api.call("cateye.connect-hub.status")
if status["connected"] and "system.status" in status["known_commands"]:
    response = await self.ctx.api.call(
        "cateye.connect-hub.call", command="system.status", args={}, timeout=5
    )
    if not response["error"]:
        latency_ms = response["data"]["rtt_ms"]
```

- call 返回 result、error 和可选 data。长任务可用 submit，提供 reply_api 与 call_ref，回调参数是 call_ref、result、error。
- screenshot 接受 user_id 和 blur，按插件策略限制模糊半径。返回主屏 image_base64 以及 screens、screen_count。大消息按上限自动缩图或省略副屏图像。
- subscribe 与 unsubscribe 接受 event 和 api_name。订阅者的 API 收到 event 和 data。Hub 重载后需重新订阅。
- settings.read 和 settings.update 为控制台保留，普通插件不能通过 call 或 submit 使用。

## 新接入一个本机服务

只需在本机 endpoints.json 增加声明，开发并维护一个 MaiBot 插件。例如：

```json
[{
  "name": "notes",
  "port": 8780,
  "access_token": "",
  "event": "notes.request",
  "reply": "notes.reply",
  "operations": ["status"]
}]
```

用独立随机令牌替换空值。服务向本机 127.0.0.1:8780 的 /v1/status 发送带 Authorization Bearer 的 JSON POST。客户端只绑定回环地址，校验令牌、操作名和大小，再发送 notes.request 事件。默认请求参数为 id、operation 和 args。MaiBot 订阅者校验业务权限并完成处理后回传结果。

```python
await self.ctx.api.call(
    "cateye.connect-hub.call",
    command="notes.reply",
    args={"id": data["id"], "result": {"ok": True}},
    timeout=5,
)
```

需要额外校验时，在本机绑定配置 shared_key，订阅者核验事件中的 key，回执也须带上 key。可用 field 更改操作名字段名，timeout 调整等待时间，body_limit 调整请求体字节上限。World 的主动工具调用使用 invoke 命令名、固定 console_port 和 path，限定回环 POST，按 World 面板约定传递 id、name、args，不接受远端指定的 URL。
