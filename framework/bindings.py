"""Edit the local service bindings without sending the saved secrets to the UI."""
from copy import deepcopy
import re

TEXT = ("name", "event", "reply", "field", "invoke", "path")
NUMBERS = {"port": 65535, "timeout": 3600, "body_limit": 104857600, "console_port": 65535}
PUBLIC = set(TEXT) | set(NUMBERS) | {"operations"}
KEYS = ("shared_key", "access_token")
RESERVED = {"settings.read", "settings.update", "system.status", "screenshot"}


def binding_view(items):
    result = []
    for index, item in enumerate(items):
        fields = {k: item[k] for k in PUBLIC if k in item}
        fields.update({k + "_length": len(item.get(k, "")) for k in KEYS})
        result.append({"source": index, **fields})
    return result


def parse_bindings(rows, current, ui_port):
    if not isinstance(rows, list):
        raise ValueError("接口配置需要是数组")
    result = []
    names, ports, commands = set(), {ui_port}, set(RESERVED)
    for row in rows:
        if not isinstance(row, dict) or row.keys() - PUBLIC - set(KEYS) - {"source"}:
            raise ValueError("接口包含未知字段")
        source = row.get("source")
        if source is not None and (type(source) is not int or not 0 <= source < len(current)):
            raise ValueError("接口已变更，请重新读取")
        spec = deepcopy(current[source]) if source is not None else {}
        for k in KEYS:
            value = row.get(k)
            if value:
                if not isinstance(value, str) or len(value) > 4096 or "\n" in value or "\r" in value:
                    raise ValueError("接口凭据格式无效")
                spec[k] = value
        if not spec.get("access_token"):
            raise ValueError("请设置本机接口的访问令牌")
        for k in TEXT:
            value = row.get(k, "")
            if not isinstance(value, str) or len(value) > 1024:
                raise ValueError("接口字段格式无效")
            spec[k] = value.strip()
        spec["field"] = spec["field"] or "operation"
        if not all(spec[k] for k in ("name", "reply", "event")):
            raise ValueError("请填写接口名称、事件名和回执命令")
        ops = row.get("operations")
        if (not isinstance(ops, list) or not ops or not all(
                isinstance(op, str) and re.fullmatch(r"[\w.-]+", op) for op in ops)):
            raise ValueError("允许的操作请用逗号分隔，不可为空")
        spec["operations"] = list(dict.fromkeys(ops))
        if spec["field"] in {"id", "args", "key"}:
            raise ValueError("操作字段与保留字段冲突")
        for k, limit in NUMBERS.items():
            if k == "console_port" and not spec["invoke"]:
                continue
            n = row.get(k)
            if type(n) is not int or not 1 <= n <= limit:
                raise ValueError(f"{k} 需要 1 到 {limit} 的整数")
            spec[k] = n
        if spec["name"] in names or spec["port"] in ports:
            raise ValueError("接口名或监听端口重复，请检查控制台和其他接口")
        names.add(spec["name"])
        ports.add(spec["port"])
        if spec["invoke"]:
            if not spec.get("shared_key") or not re.fullmatch(r"/[^/?#\s][^?#\s]*", spec["path"]):
                raise ValueError("主动调用需要共享密钥和以 / 开头的本机接口路径")
        else:
            for optional in ("invoke", "path", "console_port"):
                spec.pop(optional, None)
        for command in (spec["reply"], spec.get("invoke")):
            if command and command in commands:
                raise ValueError("本机命令重复或与内置命令冲突")
            if command:
                commands.add(command)
        result.append(spec)
    return result
