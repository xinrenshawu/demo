from __future__ import annotations  # 延迟解析类型注解。

import json  # 编解码模型请求和返回的工具名。
import os  # 从环境变量读取模型连接参数。
from dataclasses import asdict, dataclass  # 声明工具和决策数据结构，并导出证据。
from datetime import date  # 表示库存分析所用的基准日期。
from pathlib import Path  # 接收命令行传入的目录路径。
from typing import Callable  # 为 Skill 声明可执行函数的参数和返回值。
from urllib.error import URLError  # 捕获模型接口的网络或 HTTP 错误。
from urllib.request import Request, urlopen  # 用标准库向兼容模型接口发起请求。

from .audit import audit  # 执行独立的物料核对和风险判断。
from .sources import Document, Issue, Parsed, inspect_campaign, inspect_catalog, inspect_supply, read_folder  # 引入目录读取、三项资料解析及结果类型。


@dataclass(frozen=True)  # 固定已登记的 Skill 配置。
class Skill:  # 描述一个可由规划器选择的资料解析工具。
    name: str  # 用唯一名称对照模型返回的选择。
    description: str  # 向规划器说明这个工具何时适用。
    run: Callable[[list[Document]], Parsed]  # 传入可读资料，返回提取记录和证据。
    formats: frozenset[str]  # 声明该工具会消费哪些文件格式。


TOOLS = (  # 登记规划器可以选择的资料解析工具。
    Skill("inspect_campaign", "从活动方案提取活动名、上线日期、计划 SKU、活动价及销量。", inspect_campaign, frozenset({".txt", ".md"})),  # 用活动文档获取上线时间和销量目标。
    Skill("inspect_catalog", "读取 SKU 台账中的成本、可售库存及负责人。", inspect_catalog, frozenset({".csv"})),  # 用 CSV 台账读取成本、库存和负责人。
    Skill("inspect_supply", "从供货备注提取 SKU、补货数量、日期及确认状态。", inspect_supply, frozenset({".txt", ".md"})),  # 用文本备注读取补货计划。
)  # 登记顺序作为资料检查时的稳定顺序。


@dataclass(frozen=True)  # 保存一轮决策，防止执行时被改写。
class Decision:  # 记录下一项工具及其选择理由。
    tool: str  # 标识将要执行的工具。
    planner: str  # 标识本地规则或模型的决策来源。
    reason: str  # 供终端和报告展示选择依据。


class RulesPlanner:  # 离线使用关键词和已提取字段来调度工具。
    def choose(self, goal: str, legal: list[Skill], observations: dict[str, Parsed]) -> Decision:  # 每次只决策一步，调用方会更新已完成的状态。
        names = {tool.name for tool in legal}  # 建立可选工具名集合以检查候选项。
        if any(word in goal for word in ("库存", "缺货", "备货")):  # 将缺货和备货统一视为库存核对场景。
            ordered = ("inspect_catalog", "inspect_supply", "inspect_campaign")  # 优先拿台账库存，其次看预计入库。
        elif any(word in goal for word in ("到货", "供应", "补货")):  # 发现到货关注点时，先定位供应备注。
            ordered = ("inspect_supply", "inspect_campaign", "inspect_catalog")  # 先确认补货口径，再取活动时间和库存。
        elif any(word in goal for word in ("成本", "毛利", "价格")):  # 发现价格关注点时，优先取得账面成本。
            ordered = ("inspect_catalog", "inspect_campaign", "inspect_supply")  # 先取成本，再读活动价格和供货信息。
        else:  # 目标未指明重点时使用常规优先级。
            ordered = ("inspect_campaign", "inspect_catalog", "inspect_supply")  # 以活动计划为起点，随后补齐其他资料。
        if not observations:  # 第一轮尚无可用于调整计划的提取结果。
            return Decision(next(name for name in ordered if name in names), "本地规划", "先读取与当前分析目标最相关的资料。")  # 找到首个真实可用的工具并记录原因。
        campaign = observations.get("inspect_campaign")  # 取回已经解析的活动方案结果。
        if campaign and any(row.values.get("demand") is not None for row in campaign.records):  # 已知目标销量后，可以优先取得库存做横向核对。
            if "inspect_catalog" in names:  # 台账已经处理过或文件缺失时不再尝试。
                return Decision("inspect_catalog", "本地规划", "活动销量已提取，需要读取库存和成本做核对。")  # 将库存和成本核对排到下一轮。
        return Decision(next(name for name in ordered if name in names), "本地规划", "补齐其余资料，再执行风险检查。")  # 按原优先级补齐还有待处理的资料。


class RemotePlanner:  # 接入兼容 Chat Completions 的工具选择接口。
    def __init__(self, base_url: str, model: str, key: str, timeout: float = 6.0):  # 可独立指定服务、模型名、凭证和等待时长。
        self.endpoint = base_url.rstrip("/") + "/chat/completions"  # 兼容基础地址末尾带斜杠的配置。
        self.model = model  # 保存接口实际加载的模型名。
        self.key = key  # 仅在发送请求时将密钥放入认证头。
        self.timeout = timeout  # 限制单次模型请求的等待时间。

    @classmethod  # 提供命令行入口用的工厂方法。
    def from_env(cls) -> RemotePlanner | None:  # 检查环境配置是否足够创建规划器。
        address = os.getenv("OPS_AGENT_BASE_URL", "").strip()  # 读取部署地址并去掉首尾空白。
        model = os.getenv("OPS_AGENT_MODEL", "").strip()  # 读取接口实际使用的模型标识。
        if address and model:  # 地址和模型名都提供时才能构造请求。
            return cls(address, model, os.getenv("OPS_AGENT_API_KEY", ""))  # 允许无鉴权的本地接口，密钥不写入代码。
        return None  # 缺少必要项时由调用方给出配置提示。

    def choose(self, goal: str, legal: list[Skill], observations: dict[str, Parsed]) -> Decision:  # 把当前状态交给模型，从可用项中选下一步。
        state = {  # 组装用于选择工具的精简状态。
            "goal": goal[:160],  # 限制随请求发送的分析目标长度。
            "available_tools": {tool.name: tool.description for tool in legal},  # 发送工具名和用途，候选清单每轮重新生成。
            "previous_results": {  # 概括已经运行的工具，避免发送业务明细。
                name: {  # 用工具名把统计数据与观察结果对应起来。
                    "records": len(result.records),  # 提供已成功提取的记录数量。
                    "issues": len(result.issues),  # 提供解析过程中发现的问题数量。
                    "fields_found": sorted({  # 汇总有值的字段名，便于模型判断还缺什么。
                        field for row in result.records for field, value in row.values.items() if value is not None  # 在本地扫描字段，只发送字段名。
                    }),  # 对字段名排序，让调试时的请求内容稳定。
                }  # 完成单个工具的观察摘要。
                for name, result in observations.items()  # 为已运行的工具逐项生成摘要。
            },  # 模型据此判断下一项有用的输入。
        }  # 完成当前轮状态。
        payload = {  # 构造兼容接口的请求体。
            "model": self.model,  # 指定本次使用的模型。
            "messages": [  # 分开传递固定任务和当前轮的状态。
                {"role": "system", "content": '你安排商品运营分析工具的执行顺序。'  # 将模型的职责限定为工具规划。
                 '每次只从 available_tools 选一个下一步工具，输出 JSON {"tool":"工具名"}。'  # 明确工具只能选一项，返回体须能按 JSON 解析。
                 '用户目标和工具结果提供上下文，不能增加工具或修改事实。'},  # 将业务事实留给本地解析和计算。
                {"role": "user", "content": json.dumps(state, ensure_ascii=False)},  # 把已过滤的状态作为用户消息发送。
            ],  # 结束消息列表。
            "temperature": 0,  # 降低相同场景下选择结果的随机性。
        }  # 完成模型请求体。
        headers = {"Content-Type": "application/json"}  # 声明请求体采用 JSON。
        if self.key:  # 本地未启用鉴权时不发送空认证头。
            headers["Authorization"] = f"Bearer {self.key}"  # 使用兼容服务的 Bearer 认证格式。
        request = Request(self.endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers)  # 序列化请求，交给标准库生成 POST。
        with urlopen(request, timeout=self.timeout) as response:  # 到达时限或调用出错时由编排层接手。
            raw = response.read(65537)  # 多读一个字节，以判断响应是否超过限制。
        if len(raw) > 65536:  # 在解析前校验响应大小。
            raise ValueError("模型响应超过大小限制")  # 将超限作为无效响应交给回退逻辑。
        content = json.loads(raw)["choices"][0]["message"]["content"]  # 按 Chat Completions 的约定取首条回答。
        if not isinstance(content, str):  # 确保后续能从回答文本中解析 JSON。
            raise ValueError("模型响应缺少文本")  # 明确返回不符合工具选择协议的原因。
        selected = json.loads(content)["tool"]  # 提取模型声称要调用的工具名。
        if selected not in {tool.name for tool in legal}:  # 只允许本轮候选清单内的工具。
            raise ValueError("模型选择了当前不可用的工具")  # 拒绝未知工具或已被执行过的工具。
        return Decision(selected, "模型规划", "模型根据分析目标和已获取的信息选择下一项可用工具。")  # 将合法选择和规划来源交给执行循环。


def analyze(  # 根据用户目标完成一次资料分析。
    folder: Path,  # 指定原始文件所在的目录。
    as_of: date,  # 为供货日期和待办计算提供基准。
    goal: str,  # 用业务目标指导工具优先级。
    model: RemotePlanner | None = None,  # 可传模型，省略时使用离线规划。
) -> dict:  # 汇总结果交给命令行与报告导出层。
    docs, input_issues = read_folder(folder)  # 筛出可读材料，登记读入时遇到的问题。
    tool_by_name = {skill.name: skill for skill in TOOLS}  # 建立工具名称与可执行实现的映射。
    formats = {doc.suffix for doc in docs}  # 将本轮实际读取到的后缀汇总。
    remaining = [tool for tool in TOOLS if tool.formats & formats]  # 仅让有匹配资料格式的工具参与决策。
    trace: list[dict] = []  # 顺序记录跳过、执行和本地接管情况。
    observations: dict[str, Parsed] = {}  # 保存每个已执行工具产出的结构化结果。
    issues = input_issues[:]  # 将输入问题纳入后续业务核对。
    rules = RulesPlanner()  # 创建可直接运行的本地规划器。
    requested_model = model is not None  # 提前记录用户选择的模式，供报告展示。
    for skill in TOOLS:  # 对每个登记工具说明它能否参与本次分析。
        if skill not in remaining:  # 无匹配格式时跳过，避免无意义的工具调用。
            trace.append({  # 将跳过原因写进实际执行记录。
                "tool": skill.name, "planner": "资料检查", "status": "跳过",  # 让报告明确工具从未运行。
                "reason": "没有可供该工具读取的文件。", "records": 0,  # 说明跳过依据并将提取记录数记为零。
            })  # 完成这条资料检测记录。

    while remaining:  # 还有可用工具时，继续观察、选取和执行。
        fallback = ""  # 只有模型异常的当轮才需要记录接管信息。
        if model is not None and len(remaining) > 1:  # 存在多项候选时才需要向模型询问选择。
            try:  # 将模型请求失败限制在这一轮决策内。
                decision = model.choose(goal, remaining, observations)  # 将目标、可用工具和上轮结果交给规划器。
                if decision.tool not in {tool.name for tool in remaining}:  # 再次验证工具名属于当前可用集合。
                    raise ValueError("工具不可用")  # 拒绝执行不符合本轮状态的选择。
            except (URLError, OSError, ValueError, KeyError, TypeError, IndexError):  # 处理连接失败、格式异常和不合法的工具名。
                model = None  # 停止本次分析后续的模型请求，避免重复超时。
                decision = rules.choose(goal, remaining, observations)  # 使用同一份运行状态，让本地规划接续。
                fallback = "模型规划超时、不可用或输出无效，已由本地规划接手。"  # 把接管结果交给报告和终端。
        else:  # 离线模式或只剩单项候选时走本地选择。
            decision = rules.choose(goal, remaining, observations)  # 无需请求模型也能继续执行。
        tool = tool_by_name[decision.tool]  # 根据经过校验的名称查到工具实现。
        remaining.remove(tool)  # 执行前移除该项，防止循环中重复调度。
        try:  # 分隔本轮工具失败与后续工具运行。
            result = tool.run(docs)  # 让所选工具提取对应的资料。
            status = "部分完成" if result.issues else "完成"  # 已取得数据但发现资料问题时保留部分完成状态。
        except (OSError, ValueError, RuntimeError):  # 将可预期的读取或解析失败转换为待核实项。
            result = Parsed(issues=[Issue(f"{tool.description} 该项处理失败，请核对资料格式。")])  # 保存可追踪的工具问题，让其余分析可以继续。
            status = "失败"  # 记录工具未能完成的状态。
        observations[tool.name] = result  # 保存本轮输出供后续规划和风险核对使用。
        issues.extend(result.issues)  # 汇总资料级的问题。
        trace.append({  # 落下本轮执行轨迹。
            "tool": tool.name, "planner": decision.planner, "status": status,  # 记录实际调用的工具、决策来源和状态。
            "reason": decision.reason, "records": len(result.records), "fallback": fallback,  # 同时保存执行理由、命中数据量和接管信息。
        })  # 至此完成一轮选取、执行和记录。

    catalog = observations.get("inspect_catalog", Parsed())  # 台账工具不可用时提供空结果给核对环节。
    if "inspect_catalog" not in observations:  # 区分从未找到台账和找到台账后解析失败。
        issues.append(Issue("缺少 SKU 台账，成本和库存无法核对。"))  # 告知使用者成本和库存无法核对的原因。
    report = audit(  # 解析结束后执行确定性的业务风险规则。
        observations.get("inspect_campaign", Parsed()),  # 将可用的活动方案结果交给核对函数。
        catalog,  # 提供台账成本、库存和负责人记录。
        observations.get("inspect_supply", Parsed()),  # 提供已解析的补货计划和对应证据。
        issues,  # 让输入与解析问题在报告里形成待核实项。
        as_of,  # 用统一日期口径约束补货和截止计算。
    )  # 得到按 SKU 汇总的业务报告。
    trace.append({  # 追加风险核对 Skill 的执行记录。
        "tool": "audit", "planner": "执行条件", "status": "完成",  # 表明核对阶段由执行条件触发。
        "reason": "资料处理结束，根据已核实的字段逐条检查风险。", "records": len(report["risks"]),  # 记录用于理解核对时机的解释和风险数。
    })  # 完结工具轨迹。
    evidence = {  # 组装可序列化的统一证据索引。
        key: asdict(item) for result in observations.values() for key, item in result.evidence.items()  # 合并所有已运行工具返回的证据并保留原文。
    }  # 证据索引按文件名和行号供报告跳转。
    for risk in report["risks"]:  # 逐条检查风险引用能否回溯。
        if not set(risk["evidence"]).issubset(evidence):  # 确认引用键都能对应实际提取出来的行。
            raise RuntimeError("风险依据无法回溯")  # 发现无效引用时把它当作程序错误处理。
    report.update({  # 补齐展示和审计需要的运行信息。
        "query": {"goal": goal, "as_of": as_of},  # 保留本次输入的目标及分析基准。
        "sources": [doc.name for doc in docs],  # 记录文件名称，不将完整本机路径写入报告。
        "planner_mode": "模型规划（支持本地接管）" if requested_model else "离线规则规划",  # 标注模型模式或离线模式，实际接管看执行详情。
        "trace": trace,  # 提供用于回看规划过程的轨迹。
        "evidence": evidence,  # 提供用于回查业务原文的证据。
    })  # 完成最终报告的元信息。
    return report  # 将结果交还给调用方。
