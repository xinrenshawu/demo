from __future__ import annotations  # 延迟解析类型注解。

import json  # 将结构化报告写成机器可读取的 JSON。
from datetime import date  # 支持 JSON 输出业务日期。
from decimal import Decimal  # 支持序列化精确金额。
from html import escape  # 转义模板收到的资料内容。
from pathlib import Path  # 用路径对象写入结果文件。
from typing import Any  # 接受业务报告中多种值类型。


TOOL_NAMES = {  # 统一报告中展示的工具名称。
    "inspect_campaign": "活动方案解析",  # 标记活动方案文本的解析步骤。
    "inspect_catalog": "SKU 台账读取",  # 标记读入 CSV 台账的步骤。
    "inspect_supply": "供货备注解析",  # 标记供货消息的提取步骤。
    "audit": "风险核对",  # 标记汇总证据及计算风险的步骤。
}  # 完成工具标识与报告标签映射。


def json_value(value: Any) -> str:  # 补充标准 JSON 编码器缺少的业务对象转换。
    if isinstance(value, date):  # 日期对象需要先转换为通用字符串。
        return value.isoformat()  # 使用标准年月日形式供其他系统识别。
    if isinstance(value, Decimal):  # 金额对象需要保留十进制精度。
        return format(value, "f")  # 使用十进制定点字符串避免舍入误差。
    raise TypeError(f"无法序列化 {type(value).__name__}")  # 遇到非约定类型时主动报错。


def display(value: Any) -> str:  # 统一处理在报表中展示业务字段。
    return str(value) if value is not None else "待核实"  # 保留实际的数字零，空字段标记为待核实。


def markdown(report: dict) -> str:  # 用同一份结果构建简明 Markdown 版本。
    name = report["campaign"]["name"] or "活动名称待确认"  # 缺失活动名字时给出明确的占位值。
    summary = report["summary"]  # 取报告已经算好的汇总信息。
    lines = [  # 准备按行拼接报告的开头。
        f"# {name}｜上线风险检查", "",  # 放入带活动名称的报告标题。
        f"分析日期 {report['query']['as_of']} · 上线日期 {display(report['campaign']['launch_date'])} · {report['planner_mode']}", "",  # 说明分析日、上线日及实际使用的模式。
        f"共 {summary['sku_count']} 个 SKU，高风险 {summary['high']} 项，中风险 {summary['medium']} 项，待核实 {summary['needs_review']} 项。", "",  # 用一行概括商品数和各级风险数。
        "## 风险与依据", "",  # 开始展示可回查的风险。
    ]  # 完成报告头部。
    if not report["risks"]:  # 无规则触发时解释风险区为空的原因。
        lines.extend(["当前资料未触发已启用的检查规则。", ""])  # 将空结论限制在当前资料和已启用规则范围内。
    for risk in report["risks"]:  # 按报告的排序展示每个风险。
        refs = "、".join(risk["evidence"]) or "资料缺失"  # 使用文件名与原始行号作为证据位置。
        lines.extend([f"- **{risk['level']} · {risk['sku']} · {risk['code']}**。{risk['detail']} 依据为 {refs}。"])  # 展示风险程度、实际判断及原文依据。
    lines.extend(["", "## 待办清单", ""])  # 在独立章节列出待办。
    for task in report["tasks"]:  # 从已有任务清单逐条取内容。
        lines.append(f"- [ ] {task['sku']} · {task['action']} 负责人 {task['owner']} · 建议截止 {task['due']}。")  # 以复选项展示动作、负责人和建议截止日。
    lines.extend(["", "## 工具调用记录", ""])  # 加入工具调用轨迹章节。
    for step in report["trace"]:  # 按运行顺序解释每轮决策和工具状态。
        lines.append(f"- {TOOL_NAMES[step['tool']]} · {step['planner']} · {step['status']}。{step['reason']} {step.get('fallback', '')}".rstrip())  # 有接管时同时提供原因，清理没有接管时的尾部空格。
    return "\n".join(lines).strip() + "\n"  # 保留最终换行，使纯文本编辑器一致显示。


STYLE = (  # 将样式随报告一起生成，浏览器离线即可展示。
    '\n'  # 在生成的样式正文开头保留换行。
    ':root{color-scheme:light;--ink:#1e2d2b;--muted:#546560;--paper:#f4f6f3;--line:#dce4de;\n'  # 设置浅色主题和正文、辅助文字等基础配色。
    '--white:#fff;--green:#1d5548;--rust:#912f1f;--amber:#875013;--violet:#535286}\n'  # 设置链接和风险等级的专用颜色。
    '*{box-sizing:border-box}\n'  # 让元素声明的宽度包含边框和内边距。
    'body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}\n'  # 去掉默认外边距并指定常见中文字体回退顺序。
    'main{max-width:1140px;margin:auto;padding:36px 24px 58px}\n'  # 限制报告最大宽度，在宽屏上居中。
    'header{padding:28px 0 19px;border-bottom:1px solid var(--line);margin-bottom:21px}\n'  # 为报告标题区留出间距和底部分界。
    'h1{font-size:clamp(24px,4vw,38px);line-height:1.2;margin:0 0 12px;letter-spacing:-.035em}\n'  # 按窗口宽度调整主标题大小。
    'h2{font-size:19px;margin:0 0 12px}\n'  # 统一各章节的小标题大小与间距。
    'p{margin:6px 0}.quiet{color:var(--muted)}\n'  # 为段落设置间距，弱化辅助信息。
    '.meta{display:flex;gap:8px 23px;flex-wrap:wrap;color:var(--muted)}\n'  # 让分析日期等元信息在窄屏换行。
    '.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px}\n'  # 使用四列显示首页汇总指标。
    '.metric,section.content{background:white;border:1px solid var(--line);border-radius:13px;padding:17px}\n'  # 为统计块和内容区提供一致的卡片样式。
    '.metric strong{display:block;font-size:27px;line-height:1.25}\n'  # 放大汇总数字使其便于扫读。
    '.metric.high strong,.risk-high{color:var(--rust)}.metric.medium strong,.risk-medium{color:var(--amber)}\n'  # 以不同颜色标记高风险和中风险。
    '.metric.review strong,.risk-review{color:var(--violet)}\n'  # 为待核实类别设置单独的颜色。
    'section.content{margin-bottom:16px;padding:19px}\n'  # 分隔报告的相邻章节。
    '.risk-list{display:grid;gap:10px}\n'  # 为风险条目留出行间距。
    '.risk{border:1px solid var(--line);border-radius:9px;padding:11px 13px}\n'  # 为每个风险条目提供边框和内部间距。
    '.risk strong{font-size:15px}.risk small{display:inline-block;margin-right:9px}\n'  # 区分风险等级和条目标题。
    'a{color:var(--green);text-decoration-thickness:1px;text-underline-offset:3px}\n'  # 使资料定位链接易识别、易点击。
    '.refs{font-size:13px;display:flex;gap:8px 12px;flex-wrap:wrap}\n'  # 同一风险有多条证据时自动换行。
    '.table-wrap{overflow-x:auto}\n'  # 在窄窗口允许表格内横向滚动。
    'table{width:100%;border-collapse:collapse;text-align:left;font-size:14px}\n'  # 统一待办和 SKU 明细的表格排版。
    'th,td{padding:8px 9px;border-bottom:1px solid var(--line);vertical-align:top}\n'  # 对齐表格单元格，并用横线分隔记录。
    'th{color:var(--muted);font-weight:600}td:first-child{white-space:nowrap}\n'  # 让表头区别于普通行，并保持标识列完整。
    '.trace{margin:0;padding-left:24px}.trace li+li{margin-top:9px}\n'  # 给工具执行步骤留出阅读间距。
    'details{border-top:1px solid var(--line);padding:8px 0}\n'  # 给各条可折叠原文设置分隔线。
    'summary{cursor:pointer;color:var(--green)}details:target{background:#eef5ef}\n'  # 标明折叠控件可点击，高亮跳转目标。
    'blockquote{margin:7px 0;padding:7px 12px;border-left:3px solid var(--line);white-space:pre-wrap;overflow-wrap:anywhere;background:#f7faf7}\n'  # 原文引用保留空格和换行，长文字也能断行。
    '@media(max-width:640px){main{padding:20px 13px}.metrics{grid-template-columns:1fr 1fr;gap:8px}}\n'  # 窄屏改成两列指标并缩小左右留白。
)  # 结束报告内置样式。


def html_report(report: dict) -> str:  # 构建含证据跳转的离线 HTML 报告。
    def h(value: Any) -> str:  # 统一所有业务字段的安全展示方式。
        return escape(display(value), quote=True)  # 转义尖括号、引号等 HTML 特殊字符。

    summary = report["summary"]  # 读取首页需要的指标。
    campaign = report["campaign"]["name"] or "活动名称待确认"  # 为缺失的活动标题提供清晰状态。
    labels = {"高": "high", "中": "medium", "待核实": "review"}  # 将风险等级映射为样式类名。
    anchors = {ref: f"evidence-{index}" for index, ref in enumerate(report["evidence"], 1)}  # 为每个原文证据分配安全、固定的页内锚点。
    metrics = "".join(  # 依次生成四个统计块。
        f'<div class="metric {style}"><strong>{value}</strong><span>{label}</span></div>'  # 显示该指标的数值和名称。
        for label, value, style in (  # 用名称、统计值及样式类型组织指标。
            ("活动 SKU", summary["sku_count"], ""),  # 统计计划中参与检查的商品。
            ("高风险", summary["high"], "high"),  # 显示已触发的高风险数。
            ("中风险", summary["medium"], "medium"),  # 显示已触发的中风险数。
            ("待核实", summary["needs_review"], "review"),  # 提醒待人工核实的资料问题。
        )  # 完成统计指标定义。
    )  # 将指标 HTML 合并为一个区块。
    cards: list[str] = []  # 收集各风险条目的 HTML。
    for risk in report["risks"]:  # 遍历风险并为每项补齐可见的依据。
        refs = " ".join(  # 将相关证据的页内链接合并显示。
            f'<a href="#{anchors[ref]}">{h(ref)}</a>' for ref in risk["evidence"]  # 链接使用已分配的锚点，文字显示原文件位置。
        ) or "缺少支撑资料"  # 原始文件缺失时明确依据暂不可供核对。
        cards.append(  # 生成当前风险的内容块。
            f'<article class="risk"><small class="risk-{labels[risk["level"]]}">{h(risk["level"])}</small>'  # 使用与风险等级对应的颜色。
            f'<strong>{h(risk["sku"])}　{h(risk["code"])}</strong><p>{h(risk["detail"])}</p>'  # 展示 SKU、风险名称和具体计算结果。
            f'<div class="refs">{refs}</div></article>'  # 附上原文链接供运营复核。
        )  # 结束当前风险条目。
    risks = "".join(cards) or '<p class="quiet">当前资料未触发已启用的检查规则。</p>'  # 空报告按当前规则无匹配的方式展示。

    def table(headers: tuple[str, ...], rows: list[tuple]) -> str:  # 统一渲染待办和明细的二维表格。
        return (  # 将结构化行列转为可滚动的片段。
            '<div class="table-wrap"><table><thead><tr>'  # 创建表格及标题行。
            + "".join(f"<th>{h(cell)}</th>" for cell in headers)  # 对每个列名执行转义并生成表头。
            + "</tr></thead><tbody>"  # 关闭表头并切换至数据行。
            + "".join("<tr>" + "".join(f"<td>{h(cell)}</td>" for cell in row) + "</tr>" for row in rows)  # 对每个数据值转义，然后写入相应单元格。
            + "</tbody></table></div>"  # 封闭表格的数据和外层容器。
        )  # 返回完整表格片段。

    tasks = table(  # 以同一套表格模板输出待办清单。
        ("关联风险", "SKU", "处理动作", "负责人", "建议截止"),  # 保留从风险关联到建议截止的可见字段。
        [(t["risk_id"], t["sku"], t["action"], t["owner"], t["due"]) for t in report["tasks"]],  # 按表头顺序提取每条待办的值。
    ) if report["tasks"] else '<p class="quiet">暂无待办。</p>'  # 无待办时给出明确状态。
    snapshots = table(  # 创建供运营复核数据口径的商品表格。
        ("SKU", "商品", "活动价", "单位成本", "目标销量", "可售库存", "计入补货"),  # 优先展示价格、库存和本次计入的补货。
        [  # 根据已完成的逐商品核对填充表格。
            (s["sku"], s["title"], s["activity_price"], s["cost"],  # 写入 SKU、名称、活动价与账面成本。
             s["target_units"], s["stock_units"], s["counted_inbound_units"])  # 写入销量目标、账面库存和补货量。
            for s in report["sku_snapshot"]  # 为每个活动 SKU 输出一行。
        ],  # 完成核对明细的表格数据。
    ) if report["sku_snapshot"] else '<p class="quiet">待补充活动 SKU 数据。</p>'  # 活动未提取到商品时提示需补充明细。
    trace = "".join(  # 构建有序的工具执行轨迹。
        f'<li><strong>{h(TOOL_NAMES[step["tool"]])}</strong>　'  # 将程序的工具名转为能直接阅读的中文显示名。
        f'<span class="quiet">{h(step["planner"])} · {h(step["status"])}</span>'  # 展示每一步的决策来源和完成状态。
        f'<div>{h(step["reason"])} {h(step.get("fallback", ""))}</div></li>'  # 展示选择原因，若已回退则增加接管解释。
        for step in report["trace"]  # 按实际执行顺序渲染各个步骤。
    )  # 完成工具轨迹列表的内容。
    evidence = "".join(  # 为每条证据生成一项可展开的原文内容。
        f'<details id="{anchors[ref]}"><summary>{h(ref)}</summary>'  # 让折叠项可以通过对应文件位置跳转。
        f'<blockquote>{h(item["excerpt"])}</blockquote></details>'  # 使用转义后的原文文本作为引用。
        for ref, item in report["evidence"].items()  # 遍历报告已收集的证据所有条目。
    ) or '<p class="quiet">暂无原始片段。</p>'  # 没有证据可以显示时给出状态。
    names = "、".join(report["sources"]) or "暂无可读资料"  # 汇总本次实际可读文件名称。
    return (  # 将页面各区块拼成包含样式的文档。
        f"""<!doctype html>\n"""  # 声明 HTML5 版本。
        f"""<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">\n"""  # 指定中文语义、字符编码和移动端视口。
        f"""<title>{h(campaign)} · 商品运营风险报告</title><style>{STYLE}</style></head><body><main>\n"""  # 放入浏览器标题及本地内嵌样式。
        f"""<header><h1>{h(campaign)} · 上线风险检查</h1>\n"""  # 用活动名标识页面的核对对象。
        f"""<div class="meta"><span>分析日期　{h(report['query']['as_of'])}</span>\n"""  # 显示业务分析所用基准日期。
        f"""<span>上线日期　{h(report['campaign']['launch_date'])}</span>\n"""  # 显示原始资料支持的上线日期。
        f"""<span>分析目标　{h(report['query']['goal'])}</span>\n"""  # 显示用户输入的分析目标。
        f"""<span>{h(report['planner_mode'])}</span></div>\n"""  # 标记本次采用的工具规划模式。
        f"""<p class="quiet">资料　{h(names)}</p></header>\n"""  # 列出已读入资料的文件名。
        f"""<div class="metrics">{metrics}</div>\n"""  # 在首页展示汇总指标。
        f"""<section class="content"><h2>风险与依据</h2><div class="risk-list">{risks}</div></section>\n"""  # 依风险等级展示结论及依据。
        f"""<section class="content"><h2>待办清单</h2>{tasks}</section>\n"""  # 放入后续处理清单。
        f"""<section class="content"><h2>SKU 核对明细</h2>{snapshots}</section>\n"""  # 展示每个 SKU 的核对明细。
        f"""<section class="content"><h2>工具调用记录</h2><ol class="trace">{trace}</ol></section>\n"""  # 展示实际的工具调用轨迹。
        f"""<section class="content"><h2>原始资料片段</h2>{evidence}</section>\n"""  # 放入可展开的原始资料引用。
        f"""</main><script>function reveal(){{const t=document.getElementById(location.hash.slice(1));if(t&&t.tagName==="DETAILS")t.open=true}}\n"""  # 跳转到证据锚点时打开对应的折叠项。
        f"""window.addEventListener("hashchange",reveal);reveal();</script></body></html>\n"""  # 注册锚点变化事件，并兼容带锚点的首次打开。
    )  # 返回浏览器可独立加载的页面文档。


def render_outputs(report: dict, output: Path) -> Path:  # 把共用报告对象输出为三种文件。
    output.mkdir(parents=True, exist_ok=True)  # 创建本次分析的结果目录。
    (output / "report.json").write_text(json.dumps(report, default=json_value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")  # 输出保留中文、日期和金额精度的 JSON。
    (output / "report.md").write_text(markdown(report), encoding="utf-8")  # 输出适合复制和审阅的 Markdown。
    page = output / "report.html"  # 选定浏览器演示页的路径。
    page.write_text(html_report(report), encoding="utf-8")  # 写入完整的单文件 HTML。
    return page  # 将演示页的路径交给命令入口。
