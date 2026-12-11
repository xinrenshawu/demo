from datetime import date  # 导入日期类型，固定补货核对的基准时间。
import json  # 处理接口测试中的 JSON 请求和响应。
from pathlib import Path  # 定位样例和临时输入文件。
import tempfile  # 隔离测试资料，避免覆盖交付样例。
import unittest  # 使用标准库测试框架。
from unittest.mock import patch  # 为模型请求提供可替换的网络入口。
from urllib.error import URLError  # 模拟模型服务超时。

from ops_agent.agent import RemotePlanner, analyze  # 通过实际 Agent 运行样例。
from ops_agent.report import render_outputs  # 通过实际报告生成器检查输出。


BASE = Path(__file__).resolve().parents[1]  # 用测试脚本位置定位项目目录。
SAMPLE = BASE / "examples" / "活动样例"  # 指向交付包内的虚构业务样例。
DAY = date(2030, 12, 11)  # 固定在样例活动的上线前两天。


class DemoTest(unittest.TestCase):  # 分别检验风险、证据、规划、容错和导出。
    def test_sample_checks_risk_and_provenance(self):  # 验证完整样例的业务判定和原文追溯。
        out = analyze(SAMPLE, DAY, "核对活动上线前的商品运营风险")  # 用完整样例走一次真实的离线分析。
        counts = out["summary"]  # 读取项目级汇总统计。
        self.assertEqual((counts["sku_count"], counts["high"], counts["medium"], counts["needs_review"]), (4, 3, 1, 2))  # 校验商品数量及三种风险计数。
        by_id = {entry["sku"]: entry for entry in out["sku_snapshot"]}  # 按 SKU 查询核对明细，避免依赖列表位置。
        self.assertEqual(by_id["SKU-G102"]["counted_inbound_units"], 50)  # 确认有效的提前到货计入 50 件。
        self.assertEqual(by_id["SKU-G104"]["counted_inbound_units"], 0)  # 确认多种供货口径不会计入库存。
        self.assertEqual(len(out["tasks"]), len(out["risks"]))  # 验证样例中每条风险都有对应待办。
        for risk in out["risks"]:  # 检查所有样例风险的证据。
            self.assertTrue(risk["evidence"])  # 样例每条风险均应有可核对资料。
            self.assertTrue(set(risk["evidence"]).issubset(out["evidence"]))  # 确认所有引用都能查到原文。

    def test_first_tool_changes_with_goal(self):  # 验证改变分析目标会改变首个工具。
        plan = analyze(SAMPLE, DAY, "关注活动排期")["trace"]  # 使用关注排期的目标取得调用轨迹。
        stock = analyze(SAMPLE, DAY, "优先关注库存")["trace"]  # 使用优先核对库存的目标取得调用轨迹。
        self.assertEqual(plan[0]["tool"], "inspect_campaign")  # 排期场景应先读取活动方案。
        self.assertEqual(stock[0]["tool"], "inspect_catalog")  # 库存场景应先读取商品台账。
        self.assertEqual(plan[-1]["tool"], "audit")  # 排期分析结束后执行独立风险核对。
        self.assertEqual(stock[-1]["tool"], "audit")  # 库存分析同样保留最后的核对步骤。

    def test_model_selects_next_tools_from_previous_results(self):  # 验证模型决策能看到上一轮已获取的信息。
        payloads = []  # 记录测试期间发给模型的精简状态。

        def model_service(request, timeout):  # 用测试函数模拟兼容的模型服务。
            self.assertEqual(request.full_url, "http://localhost:8000/v1/chat/completions")  # 校验完整的请求地址。
            self.assertEqual(timeout, 6)  # 校验网络调用中确实传入超时参数。
            payload = json.loads(request.data)  # 从 POST 数据中读取接口请求体。
            self.assertEqual(payload["model"], "demo-model")  # 确认接口收到指定的模型名。
            state = json.loads(payload["messages"][1]["content"])  # 将用户消息解码为规划状态。
            payloads.append((payload, state))  # 保存请求信息，供后续断言。
            tool = "inspect_supply" if not state["previous_results"] else "inspect_catalog"  # 有前序结果时选台账，否则先读供货。
            result = {"choices": [{"message": {"content": json.dumps({"tool": tool})}}]}  # 生成兼容接口的工具名响应。
            response = unittest.mock.MagicMock()  # 模拟实现上下文管理的 HTTP 响应。
            response.__enter__.return_value.read.return_value = json.dumps(result).encode("utf-8")  # 令读取方法返回可解析的 JSON 字节。
            return response  # 将模拟响应交还给真实的规划器。

        planner = RemotePlanner("http://localhost:8000/v1", "demo-model", "")  # 用本地演示参数构造模型客户端。
        with patch("ops_agent.agent.urlopen", side_effect=model_service):  # 把实际网络请求替换为模拟服务。
            report = analyze(SAMPLE, DAY, "核对活动排期", planner)  # 保留真实工具执行及状态更新过程。
        self.assertEqual([step["tool"] for step in report["trace"]], [  # 检查报告中记录的实际执行顺序。
            "inspect_supply", "inspect_catalog", "inspect_campaign", "audit",  # 前两项由模型演示选择，余下步骤按规则完成。
        ])  # 结束整条工具顺序的断言。
        self.assertEqual([step["planner"] for step in report["trace"][:2]], ["模型规划", "模型规划"])  # 确认实际由模型决定了前两轮。
        self.assertIn("arrival", payloads[1][1]["previous_results"]["inspect_supply"]["fields_found"])  # 确认第二轮收到了前一步的到货字段名。
        self.assertNotIn("inspect_supply", payloads[1][1]["available_tools"])  # 确认前一步的工具已从候选项移除。
        self.assertNotIn("SKU-G101", str(payloads))  # 检查请求未携带样例中的商品标识。

    def test_invalid_model_selection_falls_back_without_losing_analysis(self):  # 验证模型选了无效工具时仍能完成分析。
        result = {"choices": [{"message": {"content": '{"tool":"delete_files"}'}}]}  # 构造格式合规但工具名不允许的响应。
        planner = RemotePlanner("http://localhost:8000/v1", "demo-model", "")  # 通过真实规划器检查模型的工具选择。
        with patch("ops_agent.agent.urlopen") as request:  # 仅替换客户端的网络调用。
            request.return_value.__enter__.return_value.read.return_value = json.dumps(result).encode("utf-8")  # 按兼容接口的返回格式提供响应。
            report = analyze(SAMPLE, DAY, "关注毛利", planner)  # 运行完整分析以观察无效选择后的处理。
        self.assertTrue(report["trace"][0]["fallback"])  # 核对执行轨迹中是否记录了回退。
        self.assertEqual(report["summary"]["high"], 3)  # 核对高风险数据仍与样例一致。

    def test_model_timeout_falls_back_without_losing_analysis(self):  # 验证模型请求超时后由本地规则接管。
        planner = RemotePlanner("http://localhost:8000/v1", "demo-model", "")  # 准备待测试的模型规划器。
        with patch("ops_agent.agent.urlopen", side_effect=URLError("timed out")) as request:  # 模拟调用模型时发生超时。
            report = analyze(SAMPLE, DAY, "关注毛利", planner)  # 让实际 Agent 处理错误并继续运行。
        self.assertTrue(report["trace"][0]["fallback"])  # 检查报告记录了本地接管。
        self.assertEqual(report["summary"]["high"], 3)  # 检查预期风险数未受超时影响。
        self.assertEqual(request.call_count, 1)  # 验证本次任务不会再次请求已失败的接口。

    def test_missing_ledger_preserves_findings_without_zero_filling(self):  # 验证缺台账时不会把库存视为零。
        with tempfile.TemporaryDirectory() as temporary:  # 在临时目录构造缺少台账的场景。
            path = Path(temporary)  # 为写入测试样例构造文件路径。
            (path / "notes.md").write_text(  # 只生成活动资料。
                "活动名称：样例\n上线日期：2030-12-13\nSKU-A1 活动价 20 元，目标销量 10 件。\n",  # 写入带上线日期和单个 SKU 的最小方案。
                encoding="utf-8",  # 使用 UTF-8 保存中文信息。
            )  # 完成活动资料的写入。
            report = analyze(path, DAY, "查看是否可以上线")  # 在缺少台账的条件下运行分析。
            self.assertFalse(report["summary"]["data_complete"])  # 将报告标为资料不完整。
            self.assertIsNone(report["sku_snapshot"][0]["stock_units"])  # 保留库存未知的业务状态。
            self.assertFalse(any(r["code"] == "活动备货缺口" for r in report["risks"]))  # 验证没有推出缺库存依据的备货风险。

    def test_real_input_change_updates_calculations(self):  # 验证价格改变会影响判断，并覆盖千分位解析。
        with tempfile.TemporaryDirectory() as temporary:  # 用隔离目录存放会被修改的数据。
            path = Path(temporary)  # 将临时目录转换为文件路径对象。
            (path / "plan.md").write_text(  # 准备供两次分析共用的活动方案。
                "上线日期：2030-12-13\nSKU-A1 活动价 1,020 元，目标销量 1,000 件。",  # 提供带千分位的价格和目标销量。
                encoding="utf-8",  # 使用 UTF-8 保存文本。
            )  # 写入完整方案文件。
            table = path / "stock.csv"  # 定位每轮会被更新的台账文件。
            for cost, expected in ((1025, True), (1010, False)):  # 分别测试成本高于和低于活动价。
                table.write_text(f"sku,cost,stock\nSKU-A1,{cost},1000\n", encoding="utf-8")  # 写入当轮 SKU 成本和库存。
                report = analyze(path, DAY, "核对价格")  # 重新读取文件并进行价格判断。
                self.assertEqual(any(r["code"] == "活动价低于单位成本" for r in report["risks"]), expected)  # 检查低于成本的风险标记与预期一致。
                self.assertEqual(report["sku_snapshot"][0]["target_units"], 1000)  # 确认目标销量被完整解析成一千件。

    def test_report_contains_openable_evidence_links_and_json(self):  # 检查导出的三种格式及 HTML 证据链接。
        out = analyze(SAMPLE, DAY, "核对活动上线前的商品运营风险")  # 从样例获得含证据和风险的结果。
        with tempfile.TemporaryDirectory() as temporary:  # 为导出测试创建独立目录。
            path = Path(temporary)  # 定位不会覆盖交付文件的输出位置。
            html = render_outputs(out, path).read_text(encoding="utf-8")  # 读取报告生成器实际写出的 HTML。
            self.assertIn('href="#evidence-', html)  # 检查页面有指向证据的链接。
            self.assertIn("<details id=", html)  # 检查证据块拥有可定位的标识。
            self.assertTrue((path / "report.json").exists())  # 检查结构化 JSON 报告成功写入。
            self.assertTrue((path / "report.md").exists())  # 检查 Markdown 报告成功写入。


if __name__ == "__main__":  # 直接执行测试文件时进入测试运行器。
    unittest.main()  # 运行本文件中的所有测试用例。
