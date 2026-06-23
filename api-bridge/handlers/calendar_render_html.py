"""
财经日历 HTML 生成器 — 将采集到的财经日历数据渲染为 HTML 页面
"""

TASK_NAME = "calendar_render_html"

def handle(req):
    events = req.get("input", {}).get("events", [])
    title = req.get("input", {}).get("title", "财经日历")

    html_parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="UTF-8">',
        f"<title>{title}</title>",
        "<style>",
        "body { font-family: sans-serif; max-width: 800px; margin: 0 auto; padding: 20px; }",
        "h1 { color: #333; }",
        ".event { padding: 10px; margin: 5px 0; border-left: 3px solid #4CAF50; background: #f9f9f9; }",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>📅 {title}</h1>",
    ]

    if events:
        for ev in events:
            html_parts.append(f'<div class="event">📌 {ev}</div>')
    else:
        html_parts.append("<p>暂无事件数据</p>")

    html_parts.extend(["</body>", "</html>"])
    html = "\n".join(html_parts)

    return {
        "html": html,
        "event_count": len(events),
        "message": f"已生成 {title} HTML（{len(events)} 个事件）"
    }
