from __future__ import annotations  # 延迟求值类型注解。

from collections import defaultdict  # 为首次出现的 SKU 自动建立记录列表。
from datetime import date, timedelta  # 保存日期，并用于推算建议截止日。
from typing import Any  # 让结构化记录容纳不同类型的业务字段。

from .sources import Issue, Parsed, Record  # 取用资料解析的字段、证据和问题类型。


def unique_sources(records: list[Record]) -> list[str]:  # 获取一组记录对应的原始定位标识。
    return list(dict.fromkeys(record.source for record in records))  # 按首次出现顺序去重，避免反复展示同一行。


def merge(records: list[Record], fields: tuple[str, ...]) -> tuple[dict[str, Any], list[str]]:  # 汇总同一业务字段并识别多种说法。
    combined = {}  # 保存能确定唯一值的字段。
    conflicts = []  # 保存存在多个有效值的字段名。
    for field in fields:  # 分字段核对，保留互不冲突的数据。
        values = {record.values.get(field) for record in records} - {None}  # 空值不参与比较，也不会被解释为零。
        combined[field] = next(iter(values)) if len(values) == 1 else None  # 只有一种有效值时才将它用于计算。
        if len(values) > 1:  # 两个或以上有效值代表口径有冲突。
            conflicts.append(field)  # 把冲突字段交给后续待核实规则。
    return combined, conflicts  # 返回已定值和仍需核实的字段。


def by_sku(records: list[Record]) -> dict[str, list[Record]]:  # 以 SKU 为跨资料匹配的键。
    grouped: dict[str, list[Record]] = defaultdict(list)  # 为每个 SKU 建立记录集合。
    for record in records:  # 逐条检查解析器产出的数据。
        if "sku" in record.values:  # 跳过活动名称和上线日期等全局记录。
            grouped[record.values["sku"]].append(record)  # 同一商品的多份记录一并留下用于比对。
    return grouped  # 返回可以按 SKU 直接查询的索引。


def audit(  # 将跨资料核对的确定性规则放在同一入口。
    campaign: Parsed,  # 接收活动方案的解析结果。
    catalog: Parsed,  # 接收商品台账及对应行号。
    supply: Parsed,  # 接收到货日期、数量和确认状态。
    issues: list[Issue],  # 接收文件检查和解析阶段发现的问题。
    as_of: date,  # 指定计算备货风险的基准日期。
) -> dict[str, Any]:  # 返回可供多种报告共享的结构。
    plan_rows = by_sku(campaign.records)  # 为活动商品建立索引，确定本次检查范围。
    catalog_rows = by_sku(catalog.records)  # 为成本与库存台账建立索引。
    supply_rows = by_sku(supply.records)  # 为供应链补货消息建立索引。
    launch_rows = [row for row in campaign.records if row.values["kind"] == "launch"]  # 单独取出报告中所有上线日期记录。
    name_rows = [row for row in campaign.records if row.values["kind"] == "campaign_name"]  # 单独取出用于显示和校验的活动名称。
    launch_info, conflicting_launch = merge(launch_rows, ("day",))  # 若多个来源日期不一致则暂停使用该日期。
    campaign_info, conflicting_name = merge(name_rows, ("name",))  # 对活动名称使用相同的去重和冲突规则。
    launch = launch_info["day"]  # 取唯一可确定的上线日期。
    launch_sources = unique_sources(launch_rows)  # 保留所有日期行用于回溯。
    due = max(as_of, launch - timedelta(days=1)) if launch else as_of  # 截止日优先设为上线前一天，最早从分析日算起。
    risks: list[dict[str, Any]] = []  # 统一收集风险和待核实事项。
    snapshot = []  # 保存每个活动 SKU 的关键核对字段。

    def finding(  # 用统一结构登记一条风险及建议。
        level: str, code: str, sku: str, detail: str, action: str,  # 标明严重程度、业务含义、相关 SKU 和下一步。
        evidence: list[str] | tuple[str, ...], owner: str = "商品运营",  # 附原文依据，默认由商品运营处理。
    ) -> None:  # 风险统一进入外层收集表。
        risks.append({  # 准备在报告中新增一个项目。
            "level": level, "code": code, "sku": sku, "detail": detail,  # 保留风险类型、对象和具体判断结果。
            "action": action, "owner": owner, "due": due,  # 记录任务摘要、归属和预计截止日。
            "evidence": list(dict.fromkeys(evidence)),  # 对风险依据去重，保留原始顺序。
        })  # 完成这条风险的登记。

    for issue in issues:  # 将读文件和解析问题也纳入报告。
        finding("待核实", "资料问题", "全局", issue.message, "补齐或修正资料后重新运行分析。", issue.sources)  # 这类问题先让相关人员补齐或修正资料。
    if not launch or conflicting_name:  # 缺少可靠上线日期或活动名称冲突时需确认。
        topic = "活动名称存在冲突。" if conflicting_name else ""  # 先写活动名称方面可能存在的问题。
        if not launch:  # 上线日期无法确定时补充具体原因。
            topic += "上线日期存在冲突。" if conflicting_launch else "缺少已确认的上线日期。"  # 区分多个日程说法与根本没有有效日期。
        finding("待核实", "活动信息待确认", "全局", topic, "确认活动名称和上线日期。", unique_sources(name_rows + launch_rows))  # 将缺失或冲突转为待核实并引用现存记录。
    elif launch < as_of:  # 过了上线日仍使用当前资料时提醒时间口径。
        finding("待核实", "复核日期晚于上线", "全局", f"分析日期 {as_of} 晚于上线日 {launch}。", "确认活动是否改期，并补充当日库存快照。", unique_sources(launch_rows))  # 建议查改期情况并补取对应日期库存。

    if not plan_rows and not any("活动资料缺少" in issue.message for issue in issues):  # 活动无 SKU 且解析阶段未提醒时追加一次问题。
        finding("待核实", "缺活动 SKU", "全局", "活动明细中没有可分析的 SKU。", "补充活动 SKU、活动价及目标销量。", [])  # 给出需要补充的活动明细字段。

    for sku, planned in sorted(plan_rows.items()):  # 仅检查本场活动计划中的商品，保持排序稳定。
        ledger = catalog_rows.get(sku, [])  # 取当前 SKU 对应的成本与可售库存资料。
        shipments = supply_rows.get(sku, [])  # 取同一商品有关到货的所有记录。
        plan, plan_conflicts = merge(planned, ("price", "demand"))  # 对比不同活动资料里的价格和销量。
        item, item_conflicts = merge(ledger, ("cost", "stock", "owner", "title"))  # 对比台账中的库存、金额及负责人。
        owner = item["owner"] or "商品运营"  # 台账没有明确负责人时交由商品运营团队。
        source_refs = unique_sources(planned + ledger)  # 将计算依赖的活动行和台账行保存为证据。
        price, cost, target, stock = plan["price"], item["cost"], plan["demand"], item["stock"]  # 保存四个核心数值供接下来的计算使用。
        shipments_data = {tuple(row.values[key] for key in ("arrival", "quantity", "confirmed")) for row in shipments}  # 用日期、数量和状态组成业务口径，去掉重复消息。
        inbound = 0  # 初始无可计入补货，满足日期和确认条件再增加。
        shipment_sources = unique_sources(shipments)  # 保留补货原话供数字推导说明引用。

        conflict_fields = {  # 将内部字段名翻译成业务报告中的用词。
            "price": "活动价", "demand": "目标销量", "cost": "单位成本", "stock": "可售库存",  # 提供价格、成本和库存字段的中文名称。
            "owner": "负责人", "title": "商品名称",  # 提供负责人和商品名称的中文标签。
        }  # 完成业务字段映射。
        conflicts = list(dict.fromkeys(plan_conflicts + item_conflicts))  # 合并来自两类资料的字段冲突。
        if conflicts:  # 有实际冲突才新增待核实事项。
            fields = "、".join(conflict_fields[field] for field in conflicts)  # 把多个冲突字段合并成一条好读的说明。
            finding("待核实", "资料冲突", sku, f"{fields} 在资料中存在多个值。", "确认有效资料版本，更新字段后重新分析。", source_refs, owner)  # 请求业务人员指定正确的资料版本。

        missing = []  # 收集缺少有效值的关键字段。
        for key, value, title in (  # 逐项对照字段键、实际值和展示标签。
            ("price", price, "活动价"), ("demand", target, "目标销量"),  # 活动方案必须提供价格和销量。
            ("cost", cost, "单位成本"), ("stock", stock, "可售库存"),  # 价格及备货核验分别需要成本和库存。
        ):  # 准备判断每个核心字段是否可用。
            if value is None and key not in conflicts:  # 有冲突的字段已经单独报告，此处避免重复。
                missing.append(title)  # 只登记确实缺失的字段。
        if missing:  # 核心字段齐全时不创建缺项待办。
            finding("待核实", "关键字段缺失", sku, "缺少" + "、".join(missing) + "。", "从商品台账和活动方案补齐缺失字段。", source_refs, owner)  # 提示从相应业务资料补齐关键字段。

        if price is not None and cost is not None and price < cost:  # 有明确价格和成本时才判断是否低于成本。
            finding("高", "活动价低于单位成本", sku, f"活动价 {price:.2f} 元，单位成本 {cost:.2f} 元，单件差额 {cost-price:.2f} 元。", "复核活动价与单位成本，确认是否调整活动价。", source_refs, owner)  # 记录单件差额和价格复核动作。

        if len(shipments_data) > 1:  # 同一 SKU 出现多套不一致口径时不直接相加。
            finding("待核实", "补货口径冲突", sku, "同一 SKU 的到货日期、数量或确认状态不一致，暂未计入补货。", "向供应链确认实际批次和可在上线前到货的数量。", unique_sources(shipments), "供应链")  # 请供应链确认批次和有效数量。
        elif shipments_data:  # 有且只有一套口径时进入日期和状态核验。
            arrival, quantity, confirmed = next(iter(shipments_data))  # 取已去重的预计到货日、数量和确认状态。
            if launch and arrival and quantity is not None and confirmed and as_of <= arrival < launch:  # 只计入分析当天及以后、上线日前已确认的到货。
                inbound = quantity  # 将唯一且有效的补货量计入备货。
            elif launch and arrival and target is not None and stock is not None and target > stock:  # 在当前库存不够时分析未计入的补货因素。
                if arrival >= launch:  # 上线当天或其后到货均无法证明上线前可用。
                    finding("中", "补货与上线时间冲突", sku, f"备注到货日为 {arrival}，活动上线日为 {launch}，上线前可用量待确认。", "核实能否提前到货或调整上线时间。", unique_sources(shipments + launch_rows), "供应链")  # 写出两个日期，形成调整到货时间的待办。
                elif not confirmed:  # 到货日早于上线，但供应方尚未确认。
                    finding("待核实", "补货尚待确认", sku, f"备注提到 {arrival} 的补货，尚缺到货确认。", "确认到货时间和数量，再更新活动可售量。", unique_sources(shipments), "供应链")  # 要求确认预计日期和可用数量。

        if stock is not None and target is not None and stock + inbound < target:  # 库存及目标都有值且预计可售量不足才计算缺口。
            gap = target - stock - inbound  # 用目标减当前库存和可信补货量。
            finding(  # 准备登记备货不足的风险。
                "高", "活动备货缺口", sku,  # 该规则触发后按高风险处理。
                f"目标销量 {target} 件，可售库存 {stock} 件，已计入上线前补货 {inbound} 件，按当前已核实资料还差 {gap} 件。",  # 展示用于计算的输入和缺口数。
                "确认是否调拨或补货，必要时调整目标销量。",  # 建议先确认调拨或补货，再评估目标调整。
                source_refs + shipment_sources + launch_sources, "供应链",  # 引用台账、活动、补货与上线日期原文。
            )  # 保留完整的备货风险及处理依据。
        snapshot.append({  # 为每个活动 SKU 生成一行结构化核对结果。
            "sku": sku, "title": item["title"], "activity_price": price,  # 保留商品标识、名称以及促销活动价。
            "cost": cost, "target_units": target, "stock_units": stock,  # 展示成本、销量目标和账面可售量。
            "counted_inbound_units": inbound, "evidence": list(dict.fromkeys(source_refs + shipment_sources + launch_sources)),  # 保留本次计入的补货量及完整证据索引。
        })  # 结束当前商品核对结果。

    priority = {"高": 0, "中": 1, "待核实": 2}  # 设定风险显示和待办生成顺序。
    risks.sort(key=lambda item: (priority[item["level"]], item["sku"], item["code"]))  # 同一等级按商品和风险类型稳定排序。
    tasks = []  # 收集每条风险衍生出的处理事项。
    for index, risk in enumerate(risks, 1):  # 按排序结果为风险和待办分配对应编号。
        risk["id"] = f"R{index:02d}"  # 提供可供待办反查的风险编号。
        tasks.append({  # 创建与当前风险直接关联的一条待办。
            "id": f"T{index:02d}", "risk_id": risk["id"], "sku": risk["sku"],  # 保存自身编号、对应风险及商品标识。
            "action": risk["action"], "owner": risk["owner"], "due": risk["due"],  # 将处理动作、负责人和截止日明文交付。
        })  # 完成该条待办的录入。
    return {  # 输出整个审核结果给报告生成器。
        "campaign": {"name": campaign_info["name"], "launch_date": launch},  # 汇总活动的名称和已核实的上线日期。
        "summary": {  # 生成首页使用的统计对象。
            "sku_count": len(snapshot), "high": sum(r["level"] == "高" for r in risks),  # 统计活动 SKU 和高风险条数。
            "medium": sum(r["level"] == "中" for r in risks),  # 单独计算中风险的条数。
            "needs_review": sum(r["level"] == "待核实" for r in risks),  # 统计需要人为核实的事项数量。
            "data_complete": not any(r["level"] == "待核实" for r in risks),  # 没有待核实事项时标为资料完整。
        },  # 截止此处的字段用于概览展示。
        "sku_snapshot": snapshot,  # 提供各商品的输入和计算口径明细。
        "risks": risks,  # 提供按等级排序的风险与证据关联。
        "tasks": tasks,  # 提供可分工处理的待办列表。
    }  # 结束业务分析结果。
