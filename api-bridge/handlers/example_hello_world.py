"""
Example handler: hello_world
─────────────────────────────
最简单的任务处理器示例。复制此文件为模板创建新任务。

用法：
  curl -X POST http://localhost:8765/task \
    -H "Content-Type: application/json" \
    -d '{"task":"hello_world","input":{}}'
"""

# ⚠️ 必须定义 TASK_NAME（英文，下划线连接）
TASK_NAME = "hello_world"

# ⚠️ 必须实现 handle(req) 函数
# req: dict，包含用户 POST 的完整 JSON（task, input, tools, output_schema, instructions）
# 返回: dict，作为 result 字段返回给调用方
def handle(req):
    name = req.get("input", {}).get("name", "World")
    return {
        "message": f"Hello, {name}!",
        "task": TASK_NAME,
        "input_received": req
    }
