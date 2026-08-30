from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


OUTPUT = Path(r"C:\Users\swork\Documents\ai股票分析\deploy\AI股票分析网站_开发机更新至服务器操作手册.docx")

BLUE = "1F4D78"
BLUE_LIGHT = "E8EEF5"
GRAY = "F2F4F7"
INK = "172033"
MUTED = "586174"
CAUTION = "7A5A00"


def set_font(run, size=10.5, bold=False, color=INK):
    run.font.name = "Microsoft YaHei"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    run._element.rPr.rFonts.set(qn("w:ascii"), "Arial")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "Arial")
    run.font.size = Pt(size)
    run.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for side, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{side}"))
        if node is None:
            node = OxmlElement(f"w:{side}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_widths(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    table_pr = table._tbl.tblPr
    tbl_w = table_pr.first_child_found_in("w:tblW")
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        table_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(sum(widths)))
    tbl_w.set(qn("w:type"), "dxa")
    grid = table._tbl.tblGrid
    for grid_col, width in zip(grid.gridCol_lst, widths):
        grid_col.set(qn("w:w"), str(width))
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width / 1440)
            tc_w = cell._tc.tcPr.tcW
            tc_w.set(qn("w:w"), str(width))
            tc_w.set(qn("w:type"), "dxa")
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def add_text(paragraph, text, size=10.5, bold=False, color=INK):
    run = paragraph.add_run(text)
    set_font(run, size=size, bold=bold, color=color)
    return run


def add_heading(doc, text, level=1):
    style = doc.styles[f"Heading {level}"]
    p = doc.add_paragraph(style=style)
    add_text(p, text, size={1: 15, 2: 12.5, 3: 11}[level], bold=True, color=BLUE if level < 3 else INK)
    p.paragraph_format.space_before = Pt(16 if level == 1 else 11)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    return p


def add_body(doc, text, bold_prefix=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.25
    if bold_prefix and text.startswith(bold_prefix):
        add_text(p, bold_prefix, bold=True)
        add_text(p, text[len(bold_prefix):])
    else:
        add_text(p, text)
    return p


def add_bullet(doc, text):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.2
    add_text(p, text)
    return p


def add_code(doc, code):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.left_indent = Inches(0.15)
    p.paragraph_format.right_indent = Inches(0.15)
    p.paragraph_format.line_spacing = 1.05
    p_pr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), GRAY)
    p_pr.append(shd)
    for index, line in enumerate(code.splitlines()):
        run = p.add_run(line)
        run.font.name = "Consolas"
        run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        run.font.size = Pt(8.7)
        run.font.color.rgb = RGBColor.from_string(INK)
        if index < len(code.splitlines()) - 1:
            run.add_break()
    return p


def add_callout(doc, title, text, color=BLUE_LIGHT):
    table = doc.add_table(rows=1, cols=1)
    set_table_widths(table, [9360])
    cell = table.cell(0, 0)
    set_cell_shading(cell, color)
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(2)
    add_text(p, title + "  ", bold=True, color=BLUE if color != "FFF4D6" else CAUTION)
    add_text(p, text)
    doc.add_paragraph().paragraph_format.space_after = Pt(1)


def setup_document():
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.85)
    section.right_margin = Inches(0.85)
    section.header_distance = Inches(0.35)
    section.footer_distance = Inches(0.35)

    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(10.5)

    for name in ("Heading 1", "Heading 2", "Heading 3"):
        style = doc.styles[name]
        style.font.name = "Microsoft YaHei"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    add_text(header, "AI 股票分析网站 | 服务器更新操作手册", size=8.5, color=MUTED)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_text(footer, "仅限受信任的管理员操作。运行数据与密钥不得通过公开链接传输。", size=8.5, color=MUTED)
    return doc


def build():
    doc = setup_document()

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(42)
    p.paragraph_format.space_after = Pt(7)
    add_text(p, "AI 股票分析网站", size=26, bold=True, color=BLUE)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(22)
    add_text(p, "开发机功能更新至局域网 / 云端服务器操作手册", size=15, color=INK)

    info = doc.add_table(rows=4, cols=2)
    set_table_widths(info, [2100, 7260])
    data = [
        ("适用架构", "开发机 Windows -> 1Panel 文件上传 -> WSL 服务 -> OpenResty / Cloudflare"),
        ("服务器应用目录", "/opt/ai-stock"),
        ("前端发布目录", "/opt/1panel/www/sites/ai-stock/index"),
        ("核心原则", "代码可以覆盖；运行数据、账号、配置和密钥必须保留。"),
    ]
    for row, (left, right) in zip(info.rows, data):
        set_cell_shading(row.cells[0], BLUE_LIGHT)
        p1, p2 = row.cells[0].paragraphs[0], row.cells[1].paragraphs[0]
        add_text(p1, left, bold=True, color=BLUE)
        add_text(p2, right)

    doc.add_paragraph()
    add_callout(doc, "重要", "本手册的常规更新流程不会覆盖服务器注册用户、会员权益、公告、后台提示词、大师配置、历史报告、.env 或第三方密钥。", "FFF4D6")

    add_heading(doc, "1. 部署结构与数据边界")
    add_body(doc, "服务器使用 OpenResty 对外提供静态网站，并将 /api/ 反向代理给仅监听 WSL 回环地址 127.0.0.1:8101 的 FastAPI。FastAPI 再调用同一 WSL 内的 Hermes Bridge（8601）。")
    add_body(doc, "以下路径属于运行数据，常规代码更新必须排除：")
    for item in [
        "/opt/ai-stock/services/api/data/：SQLite、账号、会员、公告、后台设置、提示词、大师配置、历史报告与缓存。",
        "/opt/ai-stock/services/api/.env：第三方搜索、行情等密钥和环境配置。",
        "/etc/ai-stock/：systemd 服务环境配置。",
        "/opt/ai-stock/services/api/.venv/ 与 /opt/ai-stock/api-bridge/.venv/：服务器 Python 虚拟环境。",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "2. 每次更新前检查")
    add_body(doc, "在开发机完成改动后，先运行本地检查并提交 Git。仅将已提交的代码打包发布，避免将日志、临时文件或未验证改动带到服务器。")
    add_code(doc, "git status\nnode --check apps/web/app.js\ngit add <修改的文件>\ngit commit -m \"描述本次功能更新\"")
    add_callout(doc, "检查点", "确认 git status 中没有需要发布但尚未提交的功能文件。开发机的 panel.html、日志或临时下载文件无需发布。")

    add_heading(doc, "3. 开发机生成无敏感代码包")
    add_body(doc, "在项目根目录的 PowerShell 中执行。该命令从当前 Git 提交生成代码包，并显式排除服务器运行数据和密钥。")
    add_code(doc, "$rev = git rev-parse --short HEAD\ngit archive --format=zip --output \"deploy\\ai-stock-code-$rev.zip\" HEAD -- . `\n  ':(exclude)services/api/data' ':(exclude)services/api/.env'")
    add_body(doc, "生成文件位于 deploy 目录。不要使用包含 runtime、migration、full 等名称的迁移包作为日常更新包。")
    add_callout(doc, "敏感信息", "日常代码包不应包含 .env、services/api/data、数据库、密钥或任何用户信息。若包体积异常增大，应停止上传并检查内容。", "FFF4D6")

    add_heading(doc, "4. 上传到服务器")
    add_body(doc, "登录 1Panel 后使用“文件”管理器上传 ZIP 到 WSL 的 /opt/ 目录。上传完成后，在 WSL 终端执行：")
    add_code(doc, "ls -lh /opt/ai-stock-code-<版本>.zip\n# <版本> 为 Git 短版本号，例如 78667c2")
    add_body(doc, "如果服务器已配置 SSH/SFTP，也可以使用受信任的内网 SFTP 上传；不要通过公开网盘、聊天群或未加密的公网 HTTP 下载链接传输含密钥的文件。")

    add_heading(doc, "5. 服务器标准无损更新流程")
    add_body(doc, "以下命令在目标 WSL 终端执行。将 <版本> 替换为 ZIP 文件名中的 Git 短版本号。更新开始前会备份运行数据，然后停止后端服务、覆盖代码、恢复服务并同步前端。")
    add_code(doc, "set -euo pipefail\nREV=<版本>\n\nsudo systemctl stop ai-stock-api ai-stock-bridge\n\nsudo install -d -m 700 /opt/ai-stock-backups\nsudo tar -C /opt/ai-stock -czf \"/opt/ai-stock-backups/runtime-$(date +%Y%m%d-%H%M%S).tar.gz\" services/api/data services/api/.env\n\nsudo rm -rf /opt/ai-stock-update-stage\nsudo install -d -o shilei -g shilei /opt/ai-stock-update-stage\nsudo python3 -m zipfile -e \"/opt/ai-stock-code-$REV.zip\" /opt/ai-stock-update-stage\n\nsudo rsync -a --delete \\\n  --exclude 'services/api/data/' \\\n  --exclude 'services/api/.env' \\\n  --exclude 'services/api/.venv/' \\\n  --exclude 'api-bridge/.venv/' \\\n  /opt/ai-stock-update-stage/ /opt/ai-stock/\n\nsudo chown -R shilei:shilei /opt/ai-stock\nsudo -u shilei -H /opt/ai-stock/services/api/.venv/bin/pip install -r /opt/ai-stock/services/api/requirements.txt\n\nsudo rsync -a --delete /opt/ai-stock/apps/web/ /opt/1panel/www/sites/ai-stock/index/\n\nsudo cp /opt/ai-stock/deploy/systemd/ai-stock-api.service /etc/systemd/system/\nsudo cp /opt/ai-stock/deploy/systemd/ai-stock-bridge.service /etc/systemd/system/\nsudo systemctl daemon-reload\nsudo systemctl start ai-stock-bridge ai-stock-api")
    add_callout(doc, "为什么安全", "rsync 的排除规则保证 services/api/data、.env 和虚拟环境不会被 ZIP 中的代码覆盖。运行数据备份保存在 /opt/ai-stock-backups。")

    add_heading(doc, "6. 发布后验证清单")
    add_body(doc, "服务启动后，依次执行以下检查。任一命令失败时，先查看服务日志，不要立刻重复提交个股分析任务。")
    add_code(doc, "curl --fail http://127.0.0.1:8601/health\ncurl --fail http://127.0.0.1:8101/health\nsudo systemctl status ai-stock-bridge ai-stock-api --no-pager\nsudo journalctl -u ai-stock-api -u ai-stock-bridge -n 100 --no-pager")
    checklist = [
        "浏览器访问 https://www.630683.xyz/，确认首页是新版本页面。",
        "登录已有管理员账号，确认公告、后台提示词、大师配置仍存在。",
        "登录既有普通用户账号，确认会员信息和历史报告仍可读取。",
        "浏览器开发者工具 Network 中 API 请求应为 /api/...，不能指向 127.0.0.1:8101。",
        "提交一次低风险功能验证，例如查看公告或财经问答；个股智能体任务可在 Hermes 状态正常后再验证。",
    ]
    for item in checklist:
        add_bullet(doc, item)

    add_heading(doc, "7. 前端 / OpenResty 注意事项")
    add_body(doc, "当前 1Panel 静态站点实际根目录为 /opt/1panel/www/sites/ai-stock/index。不要再将前端发布到 /opt/1panel/www/ai-stock，否则浏览器会显示 1Panel 默认页面。")
    add_body(doc, "OpenResty 配置应保留 /api/ 代理：proxy_pass http://127.0.0.1:8101;，并设置不少于 900 秒的 proxy_read_timeout，以支持长时间的智能体研究任务。")
    add_callout(doc, "Cloudflare", "外网通过 Cloudflare Tunnel 时，Tunnel 的公网域名服务应指向 http://127.0.0.1:80。启用 HTTPS 后，将 /etc/ai-stock/api.env 中 SESSION_COOKIE_SECURE=true，然后重启 ai-stock-api。")

    add_heading(doc, "8. 失败处理与回滚")
    add_body(doc, "若新版本 API 无法启动，保留错误现场并先查看日志。若需立即恢复，使用更新开始时产生的 runtime 备份恢复运行数据，并将代码回退到上一个已知正常的代码包或 Git 版本。")
    add_code(doc, "# 查找最近备份\nls -lht /opt/ai-stock-backups/ | head\n\n# 恢复某次运行数据备份（先停止 API）\nsudo systemctl stop ai-stock-api ai-stock-bridge\nsudo tar -C /opt/ai-stock -xzf /opt/ai-stock-backups/runtime-<时间>.tar.gz\nsudo chown -R shilei:shilei /opt/ai-stock/services/api/data /opt/ai-stock/services/api/.env\nsudo systemctl start ai-stock-bridge ai-stock-api")
    add_body(doc, "运行数据备份只能恢复账号、配置、报告和密钥；如果故障由代码变更造成，还需要重新发布上一个正常版本的代码包。")

    add_heading(doc, "9. 例外：迁移全部运行数据")
    add_body(doc, "只有首次部署、服务器迁移或明确需要同步账号/数据时，才使用完整运行数据迁移包。此类包包含数据库和密钥，必须通过受信任内网或 HTTPS 的 1Panel 传输，完成后从服务器删除。")
    for item in [
        "先停止 ai-stock-api 和 ai-stock-bridge，避免 SQLite 在写入时被复制。",
        "校验迁移 ZIP 的 SHA-256 后再解压。",
        "解压至 /opt/ai-stock 后，修正 data 与 .env 的所有者为 shilei:shilei。",
        "服务恢复后验证管理员、普通账号、公告、提示词、大师配置和历史报告。",
        "迁移确认成功后删除 /opt/ 下的完整运行数据 ZIP。",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "10. 日常维护建议")
    for item in [
        "每次发布前确认当前 Git 提交号，并在变更记录中写明版本和日期。",
        "保留最近 5 至 10 份 /opt/ai-stock-backups/runtime-*.tar.gz；定期转存到加密备份介质。",
        "定期检查 sudo systemctl status ai-stock-api ai-stock-bridge 和磁盘空间。",
        "生产环境建议仅通过 Cloudflare Tunnel 暴露网站；不要公开 8101、8601、9119 或 1Panel 管理端口。",
        "密钥疑似泄露时，立即在对应服务商轮换密钥，并更新服务器 .env 后重启 ai-stock-api。",
    ]:
        add_bullet(doc, item)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
