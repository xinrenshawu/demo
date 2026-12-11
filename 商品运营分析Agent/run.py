from __future__ import annotations  # 推迟求值类型注解，避免运行时依赖定义顺序。

import argparse  # 解析命令行参数并生成帮助信息。
from datetime import date  # 解析分析日期，或取机器的当天日期。
from pathlib import Path  # 用路径对象兼容 Windows 和其他系统。

from ops_agent.agent import RemotePlanner, analyze  # 引入 Agent 编排和可选的模型规划器。
from ops_agent.report import render_outputs  # 将结构化结果统一导出为三种报告。


def main() -> int:  # 运行一次完整分析，并向调用方返回退出码。
    root = Path(__file__).resolve().parent  # 以脚本所在目录定位随包样例。
    parser = argparse.ArgumentParser(description="商品运营分析 Agent")  # 创建面向命令行用户的参数解析器。
    parser.add_argument("--input", type=Path, default=root / "examples" / "活动样例", help="包含业务资料的目录")  # 指定资料目录，未提供时直接使用随包样例。
    parser.add_argument("--output", type=Path, default=root / "output", help="报告与待办输出目录")  # 指定报告目录，便于单独保存每次分析。
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today(), help="分析基准日期，格式 YYYY-MM-DD")  # 固定日期便于复现样例，不传则按实际运行日分析。
    parser.add_argument("--goal", default="核对活动上线前的商品运营风险", help="分析重点，例如优先排查库存风险")  # 让分析目标影响资料读取优先级。
    parser.add_argument("--planner", choices=("offline", "model"), default="offline", help="离线规划或模型规划")  # 默认离线运行，明确选择后才请求模型。
    args = parser.parse_args()  # 完成参数校验，非法选项在此提示用法。

    model = RemotePlanner.from_env() if args.planner == "model" else None  # 仅在模型模式下读取模型环境变量。
    if args.planner == "model" and model is None:  # 提前区分配置缺失和已经配置但请求失败。
        parser.error("模型模式需要配置 OPS_AGENT_BASE_URL 和 OPS_AGENT_MODEL。")  # 缺配置时提示要设置的变量名。
    if args.input.resolve() == args.output.resolve():  # 识别相对路径和绝对路径指向同一目录的情况。
        parser.error("资料和输出需要使用不同的目录。")  # 避免将报告写入资料目录，影响下一次输入识别。
    try:  # 将预期的输入输出错误转换成简明的命令行提示。
        report = analyze(args.input, args.as_of, args.goal, model)  # 读取原始资料，执行规划、提取与风险核对。
        html = render_outputs(report, args.output)  # 将同一份结果写成 HTML、Markdown 和 JSON。
    except (OSError, ValueError) as exc:  # 处理文件权限、目录无效等可预期错误。
        parser.error(str(exc))  # 用 argparse 输出提示并返回参数错误退出码。

    summary = report["summary"]  # 取出汇总统计，供终端快速验收。
    print(f"已分析 {summary['sku_count']} 个活动 SKU。高风险 {summary['high']} 项，中风险 {summary['medium']} 项，待核实 {summary['needs_review']} 项。")  # 在终端显示各类风险件数，方便现场核对。
    for item in report["trace"]:  # 按实际执行顺序输出工具记录。
        msg = f"  {item['tool']}  {item['status']}  {item['reason']}"  # 组合工具名、运行状态和选择原因。
        if item.get("fallback"):  # 有模型接管记录时追加解释。
            msg += " " + item["fallback"]  # 保留降级原因，便于现场演示和排查。
        print(msg)  # 显示当前步骤的完整记录。
    print(f"\n演示报告  {html.resolve()}")  # 显示浏览器可打开的报告路径。
    return 0  # 返回零表示分析和写入均完成。


if __name__ == "__main__":  # 被导入时保留入口函数，直接执行脚本时才运行。
    raise SystemExit(main())  # 将分析结果的退出码交还给系统。
