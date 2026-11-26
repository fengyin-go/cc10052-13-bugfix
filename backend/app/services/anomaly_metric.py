"""指标异常检测领域服务：管理指标值异常波动的基线对比、异常评分与误报标记。

数据链路位置：质量检测层，消费指标计算结果与时效监控告警，检测指标异常波动，
把确认异常推送给结论评审队列进入人工处置。

样本偏移类告警（AN-SR-{核对ID} / 告警类型=样本偏移）在“确认异常”这个处置入口
必须核验其关联的样本核对轮次与计划版次；告警明细携带计划比例、实际计数和判定阈值，
供处置人复核。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services.sample_ratio import RatioFormatError, parse_plan_ratio
from app.store import store


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AnomalyMetricService(BaseModuleService):
    MODULE = "anomaly_metric"
    ENTITY = "异常事件"
    OPERATION_TERM = "校验"
    LIST_FIELDS = ["异常编号", "指标编码", "基线区间", "观测值", "异常评分"]
    REQUIRED_FIELDS = ["异常编号", "指标编码", "基线区间"]
    STATUS_ORDER = ["待确认", "已确认", "误报"]
    ACTION_RULES = {"确认异常": "已确认", "标记误报": "误报"}
    NEGATIVE_ACTIONS = []

    # ---- 动作分派 ----

    def dispatch(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = context or {}
        if action in ("确认异常", "confirm_anomaly", "confirm"):
            return self.confirm_anomaly_rich(entry_id, ctx)
        if action in ("标记误报", "mark_false_positive"):
            reason = str(ctx.get("reason") or ctx.get("误报原因") or ctx.get("remark") or "")
            result = self.mark_false_positive(entry_id, reason)
            entry = store.find(self.MODULE, entry_id)
            return {"ok": result.get("ok", False), "message": result.get("message", ""),
                    "entry": entry}
        # 未知动作直接走基类状态流转，避免 dispatch/run_action 相互递归。
        entry, message = super().run_action(entry_id, action)
        return {"ok": entry is not None, "message": message, "entry": entry}

    def run_action(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        outcome = self.dispatch(entry_id, action, context)
        return outcome.get("entry"), str(outcome.get("message", ""))

    # ---- 偏移告警的计划核验 ----

    def _linked_check(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        ref_id = entry.get("关联核对ID")
        if ref_id in (None, ""):
            code = str(entry.get("异常编号", ""))
            if code.startswith("AN-SR-"):
                tail = code[len("AN-SR-"):].split("-")[0]
                if tail.isdigit():
                    ref_id = int(tail)
        if ref_id in (None, ""):
            return None
        return store.find("sample_ratio", int(ref_id))

    def verify_offset_plan(
        self, entry_id: int, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """核验偏移告警关联的计划；如处置入口回传了计划值，必须与之一致。"""
        context = context or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "异常事件不存在"}
        if entry.get("告警类型") != "样本偏移" and not str(entry.get("异常编号", "")).startswith("AN-SR-"):
            return {"ok": True, "linked": False,
                    "message": "通用指标异常，无关联样本计划需要核验"}
        check = self._linked_check(entry)
        if check is None:
            return {"ok": False, "code": "PLAN_MISSING", "errorType": "PLAN_MISSING",
                    "message": "偏移告警关联的样本核对记录不存在，计划核验失败，不能进入处置"}
        plan_version = str(check.get("计划版本", ""))
        plan_edition = str(check.get("计划版次", ""))
        planned_raw = check.get("计划值", check.get("计划比例"))
        threshold = check.get("判定阈值", 0.05)

        given_version = str(context.get("计划版本") or context.get("计划版次") or "").strip()
        if given_version and given_version not in (plan_version, plan_edition):
            return {"ok": False, "code": "PLAN_MISMATCH", "errorType": "PLAN_MISMATCH",
                    "message": (
                        f"计划版次核验不一致：处置入口提交的是「{given_version}」，"
                        f"告警关联的是「{plan_version} / {plan_edition}」，已拦截处置"
                    )}
        given_ratio = context.get("计划比例")
        if given_ratio not in (None, ""):
            try:
                if parse_plan_ratio(given_ratio) != parse_plan_ratio(planned_raw):
                    return {"ok": False, "code": "PLAN_MISMATCH", "errorType": "PLAN_MISMATCH",
                            "message": (
                                f"计划比例核验不一致：提交 {given_ratio}，"
                                f"告警关联计划比例 {check.get('计划百分比')}（{planned_raw}）"
                            )}
            except RatioFormatError as exc:
                return {"ok": False, "code": "FORMAT_ERROR", "errorType": "FORMAT_ERROR",
                        "message": str(exc)}
        summary = (
            f"计划核验通过：关联 {plan_version}（{plan_edition}），"
            f"计划比例 {check.get('计划百分比')}（{planned_raw}），"
            f"实际计数 {check.get('实际计数')}，判定阈值 {threshold}"
        )
        entry["计划核验状态"] = summary
        return {"ok": True, "linked": True, "check": check, "message": summary,
                "plan": {"计划版本": plan_version, "计划版次": plan_edition,
                         "计划比例": planned_raw, "判定阈值": threshold,
                         "实际计数": check.get("实际计数")}}

    # ---- 确认异常（处置入口） ----

    def confirm_anomaly_rich(
        self, entry_id: int, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        context = context or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "异常事件不存在", "entry": None}
        if entry.get("status") != "待确认":
            return {"ok": False, "code": "BAD_STATE", "message": "仅待确认异常可确认", "entry": entry}

        verification = self.verify_offset_plan(entry_id, context)
        if not verification.get("ok"):
            verification["entry"] = entry
            return verification

        entry["status"] = "已确认"
        entry["pending"] = False
        entry["确认时间"] = now_iso()
        if verification.get("linked"):
            entry["计划核验状态"] = verification["message"]

        review_rows = store.rows("conclusion_review")
        exp_code = str(entry.get("实验编码") or entry.get("指标编码", ""))
        if not exp_code.startswith(("EXP", "N8", "SAMP")) and "M-" in exp_code:
            exp_code = exp_code.replace("M-", "EXP_-")
        review = {
            "id": max((int(r.get("id", 0)) for r in review_rows), default=0) + 1,
            "记录编号": f"RV-AN-{entry_id}",
            "实验编码": exp_code,
            "评审结论": f"指标异常 {entry.get('异常编号', '')} 待评审处置",
            "评审角色": "数据质量",
            "评审时间": now_iso(),
            "status": "待评审",
            "pending": True,
            "abnormal": False,
            # 偏移处置凭据：计划版次 + 样本依据随处置单一并移交。
            "异常编号": entry.get("异常编号", ""),
            "告警类型": entry.get("告警类型", ""),
            "关联核对ID": entry.get("关联核对ID", ""),
            "关联处置单": entry.get("关联处置单", ""),
            "计划版本": entry.get("计划版本", ""),
            "计划版次": entry.get("计划版次", ""),
            "计划比例": entry.get("计划比例", ""),
            "计划百分比": entry.get("计划百分比", ""),
            "实际比例": entry.get("实际比例", entry.get("观测值", "")),
            "实际计数": entry.get("实际计数", ""),
            "判定阈值": entry.get("判定阈值", ""),
            "样本依据": entry.get("样本依据", ""),
            "计划核验状态": verification.get("message", entry.get("计划核验状态", "")),
        }
        review_rows.append(review)
        entry["处置记录编号"] = review["记录编号"]
        return {"ok": True, "entry": entry,
                "message": f"异常 {entry.get('异常编号')} 已确认，{verification.get('message', '计划核验完成')}，并进入评审处置"}

    def confirm_anomaly(self, entry_id: int) -> dict[str, Any]:
        """确认异常并把处置单推送到结论评审队列。"""
        return self.confirm_anomaly_rich(entry_id, {})

    def mark_false_positive(self, entry_id: int, reason: str) -> dict[str, Any]:
        """标记误报并把原因写回数据时效监控修正告警。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "待确认":
            return {"ok": False, "message": "仅待确认异常可标记误报"}
        if not reason.strip():
            return {"ok": False, "message": "标记误报必须填写原因"}
        entry["status"] = "误报"
        entry["pending"] = False
        entry["abnormal"] = True
        entry["误报原因"] = reason
        source = str(entry.get("异常编号", ""))
        if source.startswith("AN-DF-"):
            target_id = source.replace("AN-DF-", "").split("-")[0]
            if target_id.isdigit():
                fresh = store.find("data_freshness", int(target_id))
                if fresh is not None:
                    fresh["status"] = "新鲜"
                    fresh["时效等级"] = "新鲜"
                    fresh["pending"] = False
        return {"ok": True, "message": f"已标记误报（{reason}），来源告警已修正"}

    def detect_deviation(self, metric_code: str, observed: float, baseline: float) -> dict[str, Any]:
        """对比观测值与基线，偏差超阈值时登记新异常事件。"""
        if not metric_code:
            return {"ok": False, "message": "指标编码为空"}
        if baseline == 0:
            deviation = abs(observed)
        else:
            deviation = abs(observed - baseline) / abs(baseline)
        if deviation < 0.2:
            return {"ok": True, "message": f"偏差 {deviation:.2%} 未超阈值", "anomaly": False}
        rows = store.rows(self.MODULE)
        rows.append({
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "异常编号": f"AN-DV-{metric_code}-{datetime.now(timezone.utc).timestamp():.0f}",
            "指标编码": metric_code,
            "基线区间": f"[{baseline}, {baseline}]",
            "观测值": str(observed),
            "异常评分": str(round(min(deviation, 1.0), 2)),
            "status": "待确认",
            "pending": True,
            "abnormal": False,
        })
        return {"ok": True, "message": f"偏差 {deviation:.2%} 超阈值，异常已登记", "anomaly": True}

    def batch_confirm(self) -> dict[str, Any]:
        """批量确认全部高分待确认异常。"""
        pending = [
            r for r in store.rows(self.MODULE)
            if r.get("status") == "待确认" and float(str(r.get("异常评分", "0")) or 0) >= 0.7
        ]
        done = sum(1 for r in pending if self.confirm_anomaly(int(r.get("id", 0))).get("ok"))
        return {"ok": True, "message": f"高分异常批量确认 {done} 条"}

    def consume_from_metric_compute(self, metric_code: str) -> list[float]:
        """读取指标计算层最近作业产出，构造观测值序列。"""
        values = []
        for r in store.rows("metric_compute"):
            if r.get("指标编码") == metric_code and r.get("status") == "已完成":
                value = str(r.get("作业名称", "")).split("-")[-1]
                if value.replace(".", "").isdigit():
                    values.append(float(value))
        return values

    def consume_from_metric_catalog(self, metric_code: str) -> dict[str, Any]:
        """读取指标口径中心的口径版本，锁定异常检测的口径上下文。"""
        metric = next((m for m in store.rows("metric_catalog") if m.get("指标编码") == metric_code), None)
        if metric is None:
            return {"ok": False, "message": "口径不存在"}
        return {"ok": True, "口径版本": metric.get("口径版本", ""), "聚合窗口": metric.get("聚合窗口", "")}

    def export_confirmed(self, metric_code: str) -> list[dict[str, Any]]:
        """导出已确认异常清单，供报告生成器写入风险附注。"""
        return [
            {
                "异常编号": r.get("异常编号", ""),
                "观测值": r.get("观测值", ""),
                "异常评分": r.get("异常评分", ""),
                "确认时间": r.get("确认时间", ""),
            }
            for r in store.rows(self.MODULE)
            if r.get("指标编码") == metric_code and r.get("status") == "已确认"
        ]
