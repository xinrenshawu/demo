from __future__ import annotations  # 延迟解析类型注解，便于引用下文类型。

import csv  # 使用标准 CSV 解析器识别表头、列和记录。
import io  # 将已读出的文件内容转为可逐行读取的流。
import re  # 用正则识别有限范围内的业务文本格式。
from dataclasses import dataclass, field  # 定义资料结构及各实例独立的初始值。
from datetime import date  # 校验和保存业务日期。
from decimal import Decimal, InvalidOperation  # 用十进制定点运算处理价格，处理无效金额。
from functools import cached_property  # 只拆分一次原始文本，供多项提取复用。
from pathlib import Path  # 统一表示输入目录和其中文件。
from typing import Any  # 让记录支持日期、数字和文本等字段。


SKU = re.compile(r"(?<![A-Z0-9_-])SKU[-_][A-Z0-9]+(?:[-_][A-Z0-9]+)*", re.I)  # 识别 SKU 前缀、分隔符和编号，避免从更长编码中间匹配。
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")  # 提取可进一步校验的年月日文本。
MAX_FILE_BYTES = 256 * 1024  # 限制单个样例资料读取大小。
MAX_FILES = 24  # 限制一次处理的目录文件数。
NUMBER = r"-?(?:\d{1,3}(?:,\d{3})+|\d+)"  # 识别普通整数、带符号值和千分位，后续再校验范围。
PRICE = re.compile(rf"(?:计划)?(?:活动价|促销价)\s*[:：]?\s*[¥￥]?\s*({NUMBER}(?:\.\d+)?)\s*元")  # 识别带金额单位的活动价及常见同义字段。
DEMAND = re.compile(rf"(?:目标销量|计划销量|预计销售)\s*[:：]?\s*({NUMBER})\s*(?:件|个)")  # 识别目标销量、计划销量等数量表述。
INBOUND = re.compile(rf"(?:补货数量|到货数量|补货)\s*[:：]?\s*({NUMBER})\s*(?:件|个)")  # 识别带数量单位的补货描述。


@dataclass(frozen=True)  # 证据生成后保持不变，便于稳定引用。
class Evidence:  # 记录报告可以回查的资料原文位置。
    id: str  # 单行或行区间的唯一证据键。
    file: str  # 记录文件名，省去本机目录信息。
    start_line: int  # 使用从一开始的起始行号。
    end_line: int  # 保存结束行，支持 CSV 跨行记录。
    excerpt: str  # 保存有限长度的原文以便复查。


@dataclass(frozen=True)  # 保存提取时的业务记录快照。
class Record:  # 将已提取字段与证据位置关联。
    values: dict[str, Any]  # 保存价格、库存、日期等结构化字段。
    source: str  # 用证据键关联原文。


@dataclass(frozen=True)  # 固定解析过程中发现的问题。
class Issue:  # 表示无法读取、缺字段或需人工核实的情况。
    message: str  # 向报告提供可理解的问题描述。
    sources: tuple[str, ...] = ()  # 整个文件缺失时允许没有行级引用。


@dataclass  # 允许解析过程逐项追加记录。
class Parsed:  # 表示一个 Skill 的解析结果。
    records: list[Record] = field(default_factory=list)  # 为每次解析创建独立的数据列表。
    evidence: dict[str, Evidence] = field(default_factory=dict)  # 使用证据键统一管理引用。
    issues: list[Issue] = field(default_factory=list)  # 独立收集处理时遇到的问题。

    def add(self, values: dict[str, Any], evidence: Evidence) -> None:  # 接受已解析的业务数据和对应原文。
        self.evidence[evidence.id] = evidence  # 先登记证据，确保后续引用有效。
        self.records.append(Record(values, evidence.id))  # 让业务记录只保存对应证据键。

    def warn(self, message: str, evidence: Evidence | None = None) -> None:  # 将解析失败或缺项标记为待核实。
        if evidence:  # 资料内容本身可定位时附带原文。
            self.evidence[evidence.id] = evidence  # 让没有成功提取的数据也能按证据回查。
        self.issues.append(Issue(message, (evidence.id,) if evidence else ()))  # 存下异常说明及可用的原文引用。


@dataclass(frozen=True)  # 保存读入文件时的快照。
class Document:  # 为解析 Skill 提供不依赖磁盘访问的输入。
    name: str  # 使用文件名作为报告中的资料标识。
    text: str  # 保留按已识别编码解码的原文。
    suffix: str  # 文件后缀用来筛选解析工具。

    @cached_property  # 仅首次访问时拆分文本并缓存。
    def lines(self) -> list[str]:  # 提供逐行访问和原文引用所需的行列表。
        return self.text.splitlines()  # 同时兼容 Windows 和其他系统的换行。

    def cite(self, start: int, end: int | None = None) -> Evidence:  # 用一行或连续多行构造证据。
        end = end or start  # 未给出结束行时定位到单行。
        key = f"{self.name}#L{start}" if start == end else f"{self.name}#L{start}-L{end}"  # 统一用文件名和行号形成稳定键。
        return Evidence(key, self.name, start, end, "\n".join(self.lines[start - 1:end])[:600])  # 还原真实行内容并限制报告展示长度。


def read_folder(folder: Path) -> tuple[list[Document], list[Issue]]:  # 从受支持的业务目录载入有界的文本资料。
    if not folder.is_dir():  # 先校验用户传入的路径确实是目录。
        raise ValueError(f"资料目录不存在：{folder}")  # 目录无效时由命令入口显示错误。
    paths = sorted(path for path in folder.iterdir() if path.is_file() and not path.name.startswith("."))  # 只检查直接子文件，排序使限额行为可复现。
    docs: list[Document] = []  # 收集读取成功的文件。
    issues: list[Issue] = []  # 收集读取失败或格式不符的问题。
    for path in paths[:MAX_FILES]:  # 一次只读取限制范围内的文件。
        suffix = path.suffix.lower()  # 使用统一的小写后缀判断类型。
        if suffix not in {".csv", ".txt", ".md"}:  # 限定现版解析器支持的输入格式。
            issues.append(Issue(f"{path.name} 的格式暂不支持，请提供 CSV、TXT 或 Markdown。"))  # 在报告说明该文件的可替代格式。
            continue  # 跳过无法处理的类型，继续检查其他文件。
        try:  # 让单个文件的读入错误不会中断整个目录。
            with path.open("rb") as file:  # 以字节读取，之后再检测编码。
                raw = file.read(MAX_FILE_BYTES + 1)  # 额外读一个字节以判断是否超限。
            if len(raw) > MAX_FILE_BYTES:  # 校验原始字节大小，而非解码后的字符数量。
                issues.append(Issue(f"{path.name} 超过 256 KB，未读取。"))  # 记录实际跳过的大文件。
                continue  # 超限时不继续解码。
            try:  # 先尝试常见的 UTF-8 文本。
                text = raw.decode("utf-8-sig")  # 兼容部分工具导出的 UTF-8 BOM。
            except UnicodeDecodeError:  # UTF-8 无法读取时尝试另一种已支持编码。
                text = raw.decode("gb18030")  # 兼容以 GB18030 保存的中文资料。
            if not text.strip() or "\x00" in text:  # 跳过空白文件或含空字符的疑似非文本。
                issues.append(Issue(f"{path.name} 为空或不是有效的文本文件。"))  # 记录输入文件内容无效。
                continue  # 无效内容不会交给解析工具。
        except (OSError, UnicodeError):  # 文件权限和两种编码均不可读时继续处理其他文件。
            issues.append(Issue(f"{path.name} 无法读取，请检查文件权限或字符编码。"))  # 保存文件级问题供用户修正。
            continue  # 不添加无法读取的文件。
        docs.append(Document(path.name, text, suffix))  # 只保留文件名、内容及后缀。
    if len(paths) > MAX_FILES:  # 报告超出本轮目录处理范围的情况。
        issues.append(Issue(f"目录超过 {MAX_FILES} 个文件，本次只读取了按文件名排序的前 {MAX_FILES} 个。"))  # 显示所用的排序和文件数限制。
    return docs, issues  # 将有效资料和问题一起交给 Agent。


def read_money(raw: str | None) -> Decimal | None:  # 将原始金额转换为可比较的十进制值。
    if raw is None or not raw.strip():  # 缺字段或只有空白时保留缺失状态。
        return None  # 不用零代替无金额记录。
    value = raw.strip().replace("¥", "").replace("￥", "").replace("元", "").replace(",", "")  # 去掉千分位和显示单位再解析。
    try:  # 隔离金额格式异常与其他业务字段提取。
        number = Decimal(value)  # 用 Decimal 避免二进制浮点误差。
        if number.is_finite() and Decimal(0) <= number <= Decimal("1000000000"):  # 过滤负数、非有限数和超出业务范围的值。
            return number.quantize(Decimal("0.01"))  # 统一金额精度到小数点后两位。
    except InvalidOperation:  # 捕获不能解析或者无法量化的十进制值。
        pass  # 让无效金额进入下方统一缺值分支。
    return None  # 将该金额交给后续待核实规则。


def read_count(raw: str | None) -> int | None:  # 将库存、补货和销量字段规范为整数。
    if raw is None:  # 没有原始值时无需解析。
        return None  # 保留未知数量状态。
    value = raw.strip().replace(",", "")  # 去掉前后空格和千分位。
    if re.fullmatch(r"\d{1,9}", value):  # 只接受最多九位的非负整数形式。
        return int(value)  # 在通过格式校验后再转换。
    return None  # 遇到不合法的输入保留缺失状态。


def read_date(raw: str | None) -> date | None:  # 校验已从文本中提取的日期。
    try:  # 在日期字段内处理格式错误。
        return date.fromisoformat(raw) if raw else None  # 使用 ISO 日期解析器检查日历有效性。
    except ValueError:  # 非法月份、日期或格式会在此被拦下。
        return None  # 将非法日期交给待核实逻辑。


def pick(pattern: re.Pattern[str], text: str) -> str | None:  # 提取一个正则模式中捕获的业务字段。
    match = pattern.search(text)  # 在当前文本行中寻找匹配。
    return match[1] if match else None  # 取第一个捕获组，未找到则返回缺失。


def inspect_campaign(docs: list[Document]) -> Parsed:  # 解析活动标题、上线日期和每个商品的目标。
    result = Parsed()  # 初始化活动方案结果和证据容器。
    for doc in docs:  # 逐个检查可用的输入文件。
        if doc.suffix == ".csv":  # 台账由独立的 CSV 工具处理。
            continue  # 跳过非本工具所需的格式。
        for line_no, text in enumerate(doc.lines, 1):  # 同时取得原文行号和文本内容。
            line = text.strip().removeprefix("- ").replace("**", "")  # 忽略常见 Markdown 列表及加粗标记。
            evidence = doc.cite(line_no)  # 保留不经清洗的原文位置以便回查。
            title = re.match(r"活动名称\s*[:：]\s*(.+)", line)  # 识别英式或中文冒号后的活动名称。
            launch = re.match(r"(?:活动开始|上线日期|上线时间)\s*[:：]\s*(.*)", line)  # 兼容常用的上线日期字段写法。
            if title:  # 匹配到标题时作为活动级字段保存。
                result.add({"kind": "campaign_name", "name": title[1].strip()}, evidence)  # 将标题与原文引用关联。
            elif launch:  # 日期行走专门的日期提取流程。
                match = ISO_DATE.search(launch[1])  # 从日期说明中找标准格式的片段。
                day = read_date(match[0] if match else None)  # 确认提取的片段能转化为有效日期。
                if day:  # 日期有效时才能进入补货比较。
                    result.add({"kind": "launch", "day": day}, evidence)  # 将有效日期连同原文位置写入记录。
                else:  # 字段存在但内容无效时生成核实问题。
                    result.warn("活动上线日期无法解析，请使用 YYYY-MM-DD。", evidence)  # 提示使用可识别的日期格式。
            else:  # 其余文本按可选的活动商品行检查。
                sku_ids = set(SKU.findall(line.upper()))  # 对商品号统一大小写，并去重同一行的提及。
                price, demand = pick(PRICE, line), pick(DEMAND, line)  # 单独提取活动价及目标销量，允许其中缺一项。
                if len(sku_ids) > 1 and (price is not None or demand is not None):  # 有多个商品时不能可靠判断哪个价格属于谁。
                    result.warn("活动行出现多个 SKU，请将每个商品的价格和销量拆行。", evidence)  # 将该行交给业务补齐或拆分。
                elif sku_ids and (price is not None or demand is not None):  # 单个商品且至少有价格或销量时保留记录。
                    result.add({  # 写入可供 SKU 对账使用的活动明细。
                        "kind": "plan",  # 标明这是活动商品记录。
                        "sku": next(iter(sku_ids)),  # 使用已检查过的唯一 SKU。
                        "price": read_money(price),  # 将活动价格转换为十进制金额。
                        "demand": read_count(demand),  # 将销量目标转换为可计算整数。
                    }, evidence)  # 保存对应的活动明细证据。
    if not any(row.values["kind"] == "plan" for row in result.records):  # 检查是否提取到至少一条商品记录。
        result.warn("活动资料缺少可识别的 SKU、活动价或目标销量，请补充活动明细。")  # 没有可识别商品行时提示补齐必要资料。
    return result  # 返回所有已提取的活动字段和问题。


CATALOG_FIELDS = {  # 将英文和常见中文表头映射到统一字段。
    "sku": ("sku", "sku编号", "商品编码"),  # 用业务主键对齐不同资料中的商品。
    "title": ("title", "商品名称", "商品名"),  # 兼容常见的商品名称栏。
    "list_price": ("list_price", "日常售价", "挂牌价"),  # 支持原始挂牌价字段。
    "cost": ("cost", "成本", "单位成本"),  # 将各类成本栏统一为单位成本。
    "stock": ("stock", "可售库存", "库存"),  # 将台账库存栏统一按可售库存使用。
    "owner": ("owner", "负责人", "运营负责人"),  # 将负责人栏用于后续待办分派。
}  # 表头别名按每个字段的匹配顺序维护。


def inspect_catalog(docs: list[Document]) -> Parsed:  # 读取 CSV 台账的 SKU、成本、库存和负责人。
    result = Parsed()  # 初始化台账数据、证据和问题集合。
    for doc in docs:  # 允许同一目录出现多份台账。
        if doc.suffix != ".csv":  # 本工具不解析文本方案和供货备注。
            continue  # 将 TXT 或 Markdown 留给对应的解析器。
        reader = csv.DictReader(io.StringIO(doc.text, newline=""), strict=True)  # 启用标准 CSV 严格模式，同时支持引号中的换行。
        try:  # 捕获当前文件的表头或读行错误。
            headers = {name.strip().lower(): name for name in (reader.fieldnames or []) if name}  # 统一大小写与空白，同时保留原始表头以取值。
            fields = {  # 为每个逻辑字段查找实际列名。
                field_name: next((headers[a] for a in aliases if a in headers), None)  # 按支持的表头别名顺序选择首个匹配项。
                for field_name, aliases in CATALOG_FIELDS.items()  # 将同样的映射规则应用于所有业务字段。
            }  # 缺失列保留为 None。
            if not fields["sku"] or not (fields["stock"] or fields["cost"]):  # 至少要求商品编号和一种可参与核算的数据。
                result.warn("SKU 台账必须包含 SKU，并至少提供成本或可售库存。", doc.cite(1))  # 引用表头行解释为什么这个文件不能用。
                continue  # 不用无效表头猜测字段含义。
            last = reader.line_num  # 保存表头结束行，供首条数据定位。
            for row in reader:  # 按 CSV 记录而非固定物理行读取。
                source = doc.cite(last + 1, reader.line_num)  # 为当前记录定位包含的完整行区间。
                last = reader.line_num  # 将当前位置作为后续一条的起点依据。
                values = {name: (row.get(column) or "").strip() if column else "" for name, column in fields.items()}  # 从原始列提取清洗后的字段，缺列或空值统一留空。
                sku = values["sku"].upper()  # 对台账 SKU 进行大写归一化。
                if not SKU.fullmatch(sku):  # 只接受完整的商品编号。
                    result.warn("台账行缺少有效 SKU，示例为 SKU-G101。", source)  # 给出合法编号示例和问题行的引用。
                    continue  # 跳过无有效编号的记录。
                result.add({  # 保存台账提取结果。
                    "sku": sku,  # 沿用商品主键方便和其他资料关联。
                    "title": values["title"] or None,  # 无商品名称时保留缺失。
                    "list_price": read_money(values["list_price"]),  # 读取日常价格作为台账字段留存。
                    "cost": read_money(values["cost"]),  # 解析参与价差核验的单位成本。
                    "stock": read_count(values["stock"]),  # 解析可用于备货核算的库存量。
                    "owner": values["owner"] or None,  # 台账未提供负责人时交给后续默认归属判断。
                }, source)  # 使台账字段可引用原始 CSV 行。
        except csv.Error:  # CSV 格式错误时结束当前文件，保留已经产出的部分。
            result.warn("CSV 格式不完整，已保留本文件中此前成功读取的行。", doc.cite(max(reader.line_num, 1)))  # 在报告中指出失败位置。
    if not result.records:  # 检查所有 CSV 是否至少提供一条有效记录。
        result.warn("没有可用的 SKU 台账数据。")  # 明示台账不可用，避免后续把缺失库存当作零。
    return result  # 返回台账数据及对应的资料问题。


def inspect_supply(docs: list[Document]) -> Parsed:  # 将零散的供货备注整理为可核验的到货信息。
    result = Parsed()  # 初始化供货记录和证据容器。
    for doc in docs:  # 在可读资料中逐份筛查。
        if doc.suffix == ".csv":  # 不在商品台账里推断补货计划。
            continue  # 跳过 CSV 以避免混淆库存和在途数量。
        for line_no, line in enumerate(doc.lines, 1):  # 保留备注文本的物理行号。
            sku_ids = set(SKU.findall(line.upper()))  # 一行中重复出现的同一商品只计一次。
            if not sku_ids or not re.search(r"到货|补货|交付", line):  # 同时要求识别到商品编号和供应链语义。
                continue  # 略过无关闲聊及没有商品号的标题。
            evidence = doc.cite(line_no)  # 保存到货消息的原始位置。
            if len(sku_ids) > 1:  # 检查一行是否可以唯一关联商品。
                result.warn("供货备注一行涉及多个 SKU，请分别给出到货信息。", evidence)  # 多商品行要求拆开核实。
                continue  # 无法关联到唯一商品时不提取数量。
            days = set(ISO_DATE.findall(line))  # 汇总同一句里的日期候选。
            quantities = set(INBOUND.findall(line))  # 汇总同一句里的补货数量候选。
            if len(days) > 1 or len(quantities) > 1:  # 多个不一致的值需要人工判断哪一个有效。
                result.warn("同一条补货备注有多个日期或数量，请补充有效的到货口径。", evidence)  # 把单行冲突列为待核实并保留原文。
            day = read_date(next(iter(days)) if len(days) == 1 else None)  # 仅在日期说法唯一时转换成日历日期。
            quantity = read_count(next(iter(quantities)) if len(quantities) == 1 else None)  # 仅在补货数量说法唯一时转换成整数。
            confirmed = bool(  # 按正向确认与排除条件共同判断是否已确认到货。
                re.search(r"已确认到货|到货已确认", line)  # 要求有明确的已确认到货措辞。
                and not re.search(r"未确认|待确认|不确认|无法确认|延期|改期|取消", line)  # 有取消、待确认或改期描述时暂停计入。
            )  # 将组合条件落为确定的布尔值。
            if (day is None or quantity is None) and len(days) <= 1 and len(quantities) <= 1:  # 区分单纯缺字段和已记录的多值冲突。
                result.warn("供货备注缺少有效日期或补货数量，无法计入可售量。", evidence)  # 无有效日期或数量时提示补齐。
            result.add({"sku": next(iter(sku_ids)), "arrival": day, "quantity": quantity, "confirmed": confirmed}, evidence)  # 保留能提取到的字段和证据，交给核对规则使用。
    return result  # 返回供货记录、证据和待核实信息。
