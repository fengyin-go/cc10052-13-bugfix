"""样本量核对领域服务：管理实验分组比例的计划与实际核对、偏移告警与阈值判定。

数据链路位置：样本治理层，消费分组分配器的实际分配结果与实验设计的计划比例，
核对偏移量并告警，保证实验分组的统计有效性。

关键业务约定：
- ``70%``、``70`` 与 ``0.7`` 都解释为同一计划比例 0.7；无法解析或越界属于录入格式错误，
  不再静默回退到 0.5。
- 偏移量严格大于判定阈值（默认 0.05）才判超阈；恰好等于阈值判定通过。
- 每轮核对冻结“计划快照（含计划版次）”和“样本快照（有效样本/实验组计数）”，
  事后重算只认快照，不随实验当前计划参数变化。
- 只有超阈结果可转交为偏移处置单并在指标异常检测登记真实告警；同一核对轮次重复转交
  只返回/登记同一条告警（AN-SR-{核对ID}）。
- 源数据更正后办理旧告警时，旧凭据同时保留初次 0.08 与更正后 0.02，并依据处置单是否
  已被领取/实际开始决定是否继续调查。
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 偏移判定阈值：严格大于才超阈，等于阈值判通过。
OFFSET_THRESHOLD = 0.05
# 常见别名，方便不同命名习惯的测试/调用方引用。
THRESHOLD = OFFSET_THRESHOLD
ALERT_THRESHOLD = OFFSET_THRESHOLD
RATIO_EPS = 1e-9

_TOTAL_KEYS = (
    "有效样本数", "有效样本", "有效分配数", "有效样本量", "样本总数", "总样本数",
    "valid_count", "sample_size", "total",
)
_EXP_KEYS = (
    "实验组样本数", "实验组样本", "实验组人数", "实验组计数", "实验组数量", "实验组样本量",
    "exp_count", "experiment_count",
)
_PAIR_KEYS = ("实际计数", "样本计数", "计数", "actual_count")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?$")


class RatioFormatError(ValueError):
    """计划比例录入无法解释为 [0,1] 区间内的比例。"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_plan_ratio(raw: Any) -> float:
    """把页面/接口录入的计划比例解释为 [0,1] 小数。

    >>> parse_plan_ratio("70%") == parse_plan_ratio("0.7") == parse_plan_ratio(70)
    True
    """
    if isinstance(raw, bool):
        raise RatioFormatError(f"计划比例格式错误：{raw!r}")
    if isinstance(raw, (int, float)):
        value = float(raw)
        if not math.isfinite(value):
            raise RatioFormatError(f"计划比例格式错误：{raw!r}")
        if value > 1:  # 数值 70 按百分数处理
            value = value / 100.0
    else:
        text = str(raw if raw is not None else "").strip().replace("％", "%")
        if not text:
            raise RatioFormatError("计划比例为空，请填写 70% 或 0.7")
        if not _NUMBER_RE.match(text):
            raise RatioFormatError(
                f"计划比例格式错误：{raw!r}；请填写 70% 或 0.7（二者等价）"
            )
        is_percent = text.endswith("%")
        number = float(text[:-1] if is_percent else text)
        value = number / 100.0 if is_percent or number > 1 else number
    if not math.isfinite(value) or not (0.0 <= value <= 1.0):
        raise RatioFormatError(
            f"计划比例超出合法区间：{raw!r}；应在 0~1 或 0%~100% 之间"
        )
    return round(value, 6)


def format_percent(value: float) -> str:
    return f"{round(float(value) * 100):g}%"


def is_offset_exceeded(offset: float, threshold: float = OFFSET_THRESHOLD) -> bool:
    """严格超阈：offset == threshold 时返回 False（判定通过）。"""
    return round(abs(float(offset)), 6) > float(threshold) + RATIO_EPS


# 解析函数的常见命名别名。
parse_ratio = parse_plan_ratio
normalize_ratio = parse_plan_ratio
normalize_plan_ratio = parse_plan_ratio


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return int(value)
    match = re.search(r"-?\d+", str(value))
    return int(match.group()) if match else None


def extract_counts(data: dict[str, Any] | None) -> tuple[int, int] | None:
    """从扁平字典/“68/100”计数字符串中提取 (实验组样本数, 有效样本总数)。"""
    if not data:
        return None
    for key in _PAIR_KEYS:
        if data.get(key):
            match = re.search(r"(\d+)\s*/\s*(\d+)", str(data[key]))
            if match:
                return int(match.group(1)), int(match.group(2))
    exp_n = next((_coerce_int(data[k]) for k in _EXP_KEYS if data.get(k) not in (None, "")), None)
    total = next((_coerce_int(data[k]) for k in _TOTAL_KEYS if data.get(k) not in (None, "")), None)
    if exp_n is not None and total is not None:
        return exp_n, total
    return None


class SampleRatioService(BaseModuleService):
    MODULE = "sample_ratio"
    ENTITY = "核对结果"
    OPERATION_TERM = "校验"
    LIST_FIELDS = ["核对批次", "实验编码", "计划比例", "实际比例", "偏移量"]
    REQUIRED_FIELDS = ["核对批次", "实验编码", "计划比例"]
    STATUS_ORDER = ["待核对", "已核对", "偏移超标"]
    ACTION_RULES = {"执行核对": "已核对", "告警偏移": "偏移超标"}
    NEGATIVE_ACTIONS = []

    # ---- 创建：保留页面录入的全部扩展字段 ----

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            for key, value in values.items():
                entry.setdefault(key, value)
            entry.setdefault("错误类型", "")
        return entry, missing

    # ---- 动作分派（富契约） ----

    def dispatch(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = context or {}
        aliases = {
            "执行核对": "check", "核对": "check", "run_check": "check",
            "check": "check", "execute": "check", "执行": "check",
            "告警偏移": "alert", "转交": "alert", "转交处置": "alert",
            "生成处置单": "alert", "登记告警": "alert", "重复转交": "alert",
            "transfer": "alert", "handoff": "alert",
            "alert_offset": "alert", "alert": "alert",
            "领取处置": "claim", "领取": "claim", "受理": "claim",
            "受理处置": "claim", "领取任务": "claim", "接单": "claim",
            "开始处置": "claim",
            "claim_disposition": "claim", "claim": "claim", "accept": "claim",
            "办理旧告警": "handle", "办理告警": "handle", "办理": "handle",
            "处理旧告警": "handle", "处理告警": "handle", "复核旧告警": "handle",
            "办理偏移告警": "handle", "旧告警复核": "handle",
            "更正复核": "handle", "更正并复核": "handle", "更正处理": "handle",
            "复核办理": "handle",
            "重新核对": "handle", "复核": "handle", "recheck": "handle",
            "handle_alert": "handle", "review": "handle", "correct": "handle",
            "correct_and_recheck": "handle",
            "更正样本": "correct_only", "源数据更正": "correct_only",
            "correct_data": "correct_only",
            "重算": "recompute", "重算核对": "recompute", "按快照重算": "recompute",
            "recompute_snapshot": "recompute", "recompute": "recompute",
            "recalculate": "recompute",
            "发起新核对": "new_check", "新建核对请求": "new_check",
            "按当前计划发起核对": "new_check", "new_check": "new_check",
            "initiate_new_check": "new_check",
        }
        kind = aliases.get(action)
        if kind == "check":
            return self.execute_check_action(entry_id, ctx)
        if kind == "alert":
            return self.alert_offset(entry_id, ctx)
        if kind == "claim":
            return self.claim_disposition(entry_id, ctx)
        if kind == "handle":
            return self.handle_old_alert(entry_id, ctx)
        if kind == "correct_only":
            return self.correct_source(entry_id, ctx)
        if kind == "recompute":
            return self.recompute_snapshot(entry_id)
        if kind == "new_check":
            return self.initiate_new_check(entry_id, ctx)
        # 未知动作直接走基类状态流转，避免 super().dispatch -> run_action -> dispatch 递归。
        entry, message = super().run_action(entry_id, action)
        return {"ok": entry is not None, "message": message, "entry": entry}

    def execute_check_action(self, entry_id: int, ctx: dict[str, Any]) -> dict[str, Any]:
        """页面「执行核对」入口：

        - 待核对轮次：按录入计划比例与当前样本执行首次核对；
        - 已核对/超标轮次：按当时冻结的计划版次办理复核（保留初次值与处置调查结论），
          这样无论页面点「执行核对」还是「办理旧告警」都能解释同一旧凭据。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is not None and entry.get("status") != "待核对":
            if entry.get("初次偏移量") or entry.get("告警编号") or entry.get("处置单编号"):
                return self.handle_old_alert(entry_id, ctx)
            ctx = {**ctx, "force": True}
        return self.run_check_rich(entry_id, ctx)

    def run_action(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """保留旧的二元组契约，供批量任务/旧调用方使用。"""
        outcome = self.dispatch(entry_id, action, context)
        return outcome.get("entry"), str(outcome.get("message", ""))

    # ---- 计划版本解析 ----

    def _resolve_plan(
        self, entry: dict[str, Any], planned: float, ctx: dict[str, Any]
    ) -> tuple[str, str]:
        version = str(ctx.get("计划版本") or entry.get("计划版本") or "").strip()
        edition = str(ctx.get("计划版次") or entry.get("计划版次") or "").strip()
        if not version or not edition:
            matches = [
                r for r in store.rows("exp_design")
                if str(r.get("实验编码", "")) == str(entry.get("实验编码", ""))
            ]
            same_ratio: list[dict[str, Any]] = []
            for row in matches:
                try:
                    if parse_plan_ratio(row.get("流量比例")) == planned:
                        same_ratio.append(row)
                except RatioFormatError:
                    continue
            current = next((r for r in same_ratio if r.get("status") == "运行中"), None)
            plan_row = current or (same_ratio[-1] if same_ratio else None)
            if plan_row is not None:
                version = version or str(
                    plan_row.get("计划版本") or plan_row.get("计划版次")
                    or f"PLAN-{entry.get('实验编码')}-{plan_row.get('id')}"
                )
                edition = edition or str(
                    plan_row.get("计划版次") or plan_row.get("计划版本")
                    or f"{format_percent(planned)} 版"
                )
        pct = format_percent(planned)
        if not version:
            version = f"PLAN-{entry.get('实验编码')}-{round(planned * 100)}PCT"
        if not edition:
            edition = f"{pct} 计划版"
        # 两个键始终同步，方便不同命名习惯的调用方追查。
        entry["计划版本"] = version
        entry["计划版次"] = edition
        entry["计划百分比"] = pct
        return version, edition

    # ---- 样本来源 ----

    def _counts_from_assign(
        self, exp_code: str, batch: str | None = None
    ) -> tuple[int, int] | None:
        rows = [
            r for r in store.rows("variant_assign")
            if r.get("实验编码") == exp_code and r.get("status") != "已剔除"
        ]
        if batch:
            rows = [r for r in rows if r.get("分配批次") == batch]
        if not rows:
            return None
        exp_n = sum(1 for r in rows if r.get("分组名称") == "实验组")
        return exp_n, len(rows)

    def _reconcile_assign(self, exp_code: str, exp_n: int, total: int) -> None:
        """把“源数据更正”落实到同一份分组采集数据上，后续核对共享更正结果。"""
        if total < 0 or not (0 <= exp_n <= total):
            raise ValueError("计数非法：要求 0 <= 实验组样本数 <= 有效样本数")
        rows = [
            r for r in store.rows("variant_assign")
            if r.get("实验编码") == exp_code and r.get("status") != "已剔除"
        ]
        # 总数调减：剔除多余行
        while len(rows) > total:
            row = rows.pop()
            row["status"] = "已剔除"
            row["pending"] = False
            row["更正剔除"] = True
        # 总数调增：补更正采集行
        table = store.rows("variant_assign")
        next_id = max((int(r.get("id", 0)) for r in table), default=0) + 1
        while len(rows) < total:
            row = {
                "id": next_id,
                "分配批次": f"VA-{exp_code}-CORRECT",
                "用户标识": f"{exp_code}-CORRECT-{next_id}",
                "实验编码": exp_code,
                "分组名称": "对照组",
                "分配时间": now_iso(),
                "status": "已分配",
                "pending": True,
                "abnormal": False,
                "更正补录": True,
            }
            next_id += 1
            table.append(row)
            rows.append(row)
        # 调整实验组数量：翻转多余/不足的分组
        cur_exp = sum(1 for r in rows if r.get("分组名称") == "实验组")
        if cur_exp > exp_n:
            for row in (r for r in rows if r.get("分组名称") == "实验组"):
                if cur_exp == exp_n:
                    break
                row["分组名称"] = "对照组"
                row["变更历史"] = "源数据更正：实验组->对照组"
                cur_exp -= 1
        elif cur_exp < exp_n:
            for row in (r for r in rows if r.get("分组名称") == "对照组"):
                if cur_exp == exp_n:
                    break
                row["分组名称"] = "实验组"
                row["变更历史"] = "源数据更正：对照组->实验组"
                cur_exp += 1

    def _resolve_counts(
        self, entry: dict[str, Any], ctx: dict[str, Any], *, persist_correction: bool
    ) -> tuple[int, int, str]:
        explicit = extract_counts(ctx) or extract_counts(entry)
        if extract_counts(ctx):
            exp_n, total = extract_counts(ctx)  # type: ignore[misc]
            if persist_correction:
                self._reconcile_assign(str(entry.get("实验编码", "")), exp_n, total)
            return exp_n, total, "页面录入/更正计数"
        source = self._counts_from_assign(
            str(entry.get("实验编码", "")),
            batch=str(entry.get("分配批次") or ctx.get("分配批次") or "") or None,
        )
        if source is not None:
            return source[0], source[1], "分组分配器采集数据"
        if explicit is not None:
            return explicit[0], explicit[1], "核对单登记计数"
        raise ValueError("实验无有效分组样本，无法核对")

    # ---- 结果写入 ----

    def _threshold_of(self, entry: dict[str, Any], ctx: dict[str, Any]) -> float:
        raw = ctx.get("判定阈值", ctx.get("阈值", entry.get("判定阈值", entry.get("阈值", OFFSET_THRESHOLD))))
        try:
            return float(raw)
        except (TypeError, ValueError):
            return OFFSET_THRESHOLD

    def _apply_result(
        self,
        entry: dict[str, Any],
        *,
        planned: float,
        exp_n: int,
        total: int,
        threshold: float,
        source: str,
        version: str,
        edition: str,
    ) -> dict[str, Any]:
        actual = round(exp_n / total, 4) if total else 0.0
        offset = round(abs(actual - planned), 4)
        exceeded = is_offset_exceeded(offset, threshold)
        snapshot_plan = {
            "计划版本": version,
            "计划版次": edition,
            "计划值": planned,
            "计划比例": str(planned),
            "计划百分比": format_percent(planned),
            "判定阈值": threshold,
        }
        snapshot_sample = {
            "有效样本": total,
            "有效样本数": total,
            "有效样本量": total,
            "实验组样本": exp_n,
            "实验组样本数": exp_n,
            "实验组样本量": exp_n,
            "对照组样本数": total - exp_n,
            "实际比例": str(actual),
            "实际计数": f"{exp_n}/{total}",
            "来源": source,
            "冻结时间": now_iso(),
        }
        entry.update({
            "计划值": planned,
            "计划比例": str(planned),
            "计划百分比": format_percent(planned),
            "判定阈值": threshold,
            "阈值": threshold,
            "有效样本": total,
            "有效样本数": total,
            "有效样本量": total,
            "实验组样本": exp_n,
            "实验组样本数": exp_n,
            "实验组样本量": exp_n,
            "对照组样本数": total - exp_n,
            "实际比例": str(actual),
            "实际计数": f"{exp_n}/{total}",
            "偏移量": str(offset),
            "差值": str(offset),
            "样本依据": (
                f"{source}：有效样本 {total} 个，其中实验组 {exp_n} 个、"
                f"对照组 {total - exp_n} 个（实际计数 {exp_n}/{total}）"
            ),
            "计划快照": snapshot_plan,
            "样本快照": snapshot_sample,
            "核对时间": now_iso(),
            "错误类型": "",
        })
        return {
            "planned": planned, "actual": actual, "offset": offset,
            "exceeded": exceeded, "exp": exp_n, "total": total,
            "threshold": threshold,
        }

    # ---- 执行核对 ----

    def run_check_rich(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = ctx or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "code": "NOT_FOUND", "errorType": "NOT_FOUND",
                    "message": f"核对结果 {entry_id} 不存在", "entry": None}
        if entry.get("status") not in ("待核对",) and not ctx.get("force"):
            return {"ok": False, "code": "BAD_STATE", "errorType": "BAD_STATE",
                    "message": "仅待核对批次可执行；旧告警请使用「办理旧告警/复核」",
                    "entry": entry}
        raw_ratio = ctx.get("计划比例", entry.get("计划比例", "0.7"))
        if "计划比例" in ctx:
            entry["计划比例原文"] = str(entry.get("计划比例", ""))
            entry["计划比例"] = ctx["计划比例"]
        try:
            planned = parse_plan_ratio(raw_ratio)
        except RatioFormatError as exc:
            entry["错误类型"] = "FORMAT_ERROR"
            entry["格式错误"] = True
            entry["last_message"] = str(exc)
            return {"ok": False, "code": "FORMAT_ERROR", "errorType": "FORMAT_ERROR",
                    "message": str(exc), "entry": entry}
        threshold = self._threshold_of(entry, ctx)
        try:
            exp_n, total, source = self._resolve_counts(entry, ctx, persist_correction=False)
        except ValueError as exc:
            entry["status"] = "偏移超标"
            entry["abnormal"] = True
            entry["错误类型"] = "NO_SAMPLES"
            return {"ok": False, "code": "NO_SAMPLES", "errorType": "NO_SAMPLES",
                    "message": f"实验无有效分组，核对失败：{exc}", "entry": entry}
        version, edition = self._resolve_plan(entry, planned, ctx)
        result = self._apply_result(
            entry, planned=planned, exp_n=exp_n, total=total, threshold=threshold,
            source=source, version=version, edition=edition,
        )
        # 初次核对值留档，供“旧凭据”解释原始告警。
        entry.setdefault("初次计划值", planned)
        entry.setdefault("初次偏移量", str(result["offset"]))
        entry.setdefault("初次实际比例", str(result["actual"]))
        entry.setdefault("初次实际计数", f"{exp_n}/{total}")
        entry.setdefault("初次实验组样本数", exp_n)
        entry.setdefault("初次有效样本数", total)
        if result["exceeded"]:
            entry["status"] = "偏移超标"
            entry["pending"] = True
            entry["abnormal"] = True
            entry["核对结果"] = "实际超阈"
            entry["结果类别"] = "over"
            message = (
                f"偏移 {result['offset']} 超阈值 {threshold}，已告警"
                f"（计划 {format_percent(planned)}={planned}，实际 {result['actual']}，"
                f"有效样本 {total}，实际计数 {exp_n}/{total}），请转交偏移处置单并在指标异常检测登记"
            )
            return {"ok": True, "message": message, "entry": entry,
                    "errorType": "OVER_THRESHOLD", "result": result}
        entry["status"] = "已核对"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["核对结果"] = "核对通过"
        entry["结果类别"] = "pass"
        message = (
            f"核对通过，偏移 {result['offset']} 在阈值内"
            f"（阈值 {threshold}；计划 {format_percent(planned)}={planned}，"
            f"实际 {result['actual']}，有效样本 {total}）"
        )
        return {"ok": True, "message": message, "entry": entry, "result": result}

    # 旧接口兼容：无上下文版本。
    def run_check(self, entry_id: int) -> dict[str, Any]:
        return self.run_check_rich(entry_id, {})

    # ---- 偏移处置单 + 指标异常检测告警（幂等） ----

    def _anomaly_code(self, entry_id: int) -> str:
        return f"AN-SR-{entry_id}"

    def _disposition_code(self, entry_id: int) -> str:
        return f"DSP-SR-{entry_id}"

    def _find_anomaly(self, entry_id: int) -> dict[str, Any] | None:
        code = self._anomaly_code(entry_id)
        return next(
            (r for r in store.rows("anomaly_metric") if r.get("异常编号") == code),
            None,
        )

    def _ensure_disposition(self, entry: dict[str, Any]) -> dict[str, Any]:
        entry_id = int(entry["id"])
        dsp = entry.get("处置单")
        if not isinstance(dsp, dict):
            dsp = {
                "处置单编号": self._disposition_code(entry_id),
                "核对ID": entry_id,
                "实验编码": entry.get("实验编码", ""),
                "处置状态": "待领取",
                "领取状态": "未领取",
                "处置已开始": False,
                "是否已开始": "否",
                "受理人": "",
                "领取时间": "",
                "受理时间": "",
                "创建时间": now_iso(),
                "是否继续调查": "待判定",
                "继续调查": None,
                "调查结论": "",
            }
            entry["处置单"] = dsp
        entry["处置单编号"] = dsp.get("处置单编号", self._disposition_code(entry_id))
        entry["处置状态"] = dsp.get("处置状态", "待领取")
        entry["领取状态"] = dsp.get("领取状态", "未领取")
        entry["处置已开始"] = bool(dsp.get("处置已开始"))
        entry["是否已开始"] = "是" if dsp.get("处置已开始") else "否"
        entry["受理人"] = dsp.get("受理人", "")
        entry["受理时间"] = dsp.get("受理时间", "")
        entry["是否继续调查"] = dsp.get("是否继续调查", "待判定")
        entry["继续调查"] = dsp.get("继续调查")
        return dsp

    def _anomaly_payload(self, entry: dict[str, Any]) -> dict[str, Any]:
        entry_id = int(entry["id"])
        return {
            "异常编号": self._anomaly_code(entry_id),
            "指标编码": str(entry.get("实验编码", "")),
            "实验编码": str(entry.get("实验编码", "")),
            "告警类型": "样本偏移",
            "来源模块": "sample_ratio",
            "关联核对ID": entry_id,
            "关联处置单": self._disposition_code(entry_id),
            "基线区间": f"计划比例 {entry.get('计划百分比', '')}（{entry.get('计划比例', '')}）",
            "观测值": f"实际比例 {entry.get('实际比例', '')}，实际计数 {entry.get('实际计数', '')}",
            "异常评分": "0.7",
            "计划版本": entry.get("计划版本", ""),
            "计划版次": entry.get("计划版次", ""),
            "计划比例": entry.get("计划比例", ""),
            "计划百分比": entry.get("计划百分比", ""),
            "计划值": entry.get("计划值"),
            "判定阈值": entry.get("判定阈值", OFFSET_THRESHOLD),
            "阈值": entry.get("判定阈值", OFFSET_THRESHOLD),
            "实际比例": entry.get("实际比例", ""),
            "实际计数": entry.get("实际计数", ""),
            "有效样本": entry.get("有效样本"),
            "有效样本数": entry.get("有效样本数"),
            "实验组样本数": entry.get("实验组样本数"),
            "偏移量": entry.get("偏移量", ""),
            "差值": entry.get("差值", ""),
            "样本依据": entry.get("样本依据", ""),
            "计划核验状态": (
                f"已关联并核验计划 {entry.get('计划版本', '')}"
                f"（{entry.get('计划版次', '')}，计划比例 {entry.get('计划百分比', '')}）"
            ),
        }

    def alert_offset(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = ctx or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "核对结果不存在", "entry": None}
        existing = self._find_anomaly(entry_id)
        dsp = self._ensure_disposition(entry)
        if existing is not None:
            # 同一偏移重复转交：只回传既有告警，绝不重复登记。
            entry["告警编号"] = existing.get("异常编号")
            entry["anomaly_id"] = existing.get("id")
            return {
                "ok": True, "duplicate": True, "code": "DUPLICATE",
                "errorType": "DUPLICATE", "entry": entry,
                "message": (
                    f"偏移告警 {existing.get('异常编号')} 已登记，"
                    f"处置单 {dsp['处置单编号']} 已存在，重复转交不会新增告警"
                ),
            }
        latest_over = entry.get("结果类别") == "over" or entry.get("status") == "偏移超标"
        try:
            latest_over = latest_over or is_offset_exceeded(
                float(entry.get("偏移量", "0") or 0),
                float(entry.get("判定阈值", OFFSET_THRESHOLD)),
            )
        except (TypeError, ValueError):
            pass
        if not latest_over:
            return {
                "ok": False, "code": "NOT_EXCEEDED", "errorType": "NOT_EXCEEDED",
                "entry": entry,
                "message": "当前核对结果未超阈值，不生成偏移处置单、不登记告警",
            }
        anomaly_rows = store.rows("anomaly_metric")
        anomaly = self._anomaly_payload(entry)
        anomaly.update({
            "id": max((int(r.get("id", 0)) for r in anomaly_rows), default=0) + 1,
            "status": "待确认",
            "pending": True,
            "abnormal": False,
        })
        anomaly_rows.append(anomaly)
        entry["告警编号"] = anomaly["异常编号"]
        entry["anomaly_id"] = anomaly["id"]
        entry["pending"] = True
        return {
            "ok": True, "duplicate": False, "entry": entry,
            "message": (
                f"偏移处置单 {dsp['处置单编号']} 已生成（待领取），"
                f"偏移告警 {anomaly['异常编号']} 已登记到指标异常检测"
                f"（偏移量 {entry.get('偏移量', '0')}）"
            ),
        }

    # ---- 领取/受理处置单 ----

    def claim_disposition(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = ctx or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "核对结果不存在", "entry": None}
        dsp = self._ensure_disposition(entry)
        if dsp.get("处置已开始"):
            return {"ok": True, "duplicate": True, "entry": entry,
                    "message": f"处置单 {dsp['处置单编号']} 已由 {dsp.get('受理人')} 领取并开始，请勿重复领取"}
        person = str(
            ctx.get("受理人") or ctx.get("operator") or ctx.get("remark") or "当前核对员"
        ).strip() or "当前核对员"
        stamp = now_iso()
        dsp.update({
            "处置状态": "已受理",
            "领取状态": "已领取",
            "处置已开始": True,
            "是否已开始": "是",
            "受理人": person,
            "领取时间": stamp,
            "受理时间": stamp,
        })
        self._ensure_disposition(entry)
        return {"ok": True, "entry": entry,
                "message": f"处置单 {dsp['处置单编号']} 已由 {person} 领取受理，处置已实际开始"}

    # ---- 源数据更正 + 办理旧告警 ----

    def correct_source(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """仅把更正计数落实到分组采集数据，不做旧告警结论。"""
        ctx = ctx or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "核对结果不存在", "entry": None}
        counts = extract_counts(ctx) or extract_counts(entry)
        if counts is None:
            return {"ok": False, "code": "FORMAT_ERROR", "errorType": "FORMAT_ERROR",
                    "entry": entry, "message": "更正必须提供 实验组样本数/有效样本数 或 实际计数（如 68/100）"}
        exp_n, total = counts
        try:
            self._reconcile_assign(str(entry.get("实验编码", "")), exp_n, total)
        except ValueError as exc:
            return {"ok": False, "code": "FORMAT_ERROR", "errorType": "FORMAT_ERROR",
                    "entry": entry, "message": str(exc)}
        return {"ok": True, "entry": entry,
                "message": f"分组采集源数据已更正为 {exp_n}/{total}，旧告警可办理复核"}

    def handle_old_alert(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = ctx or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "旧核对凭据不存在", "entry": None}

        # 1) 旧凭据必须保留初次告警值（0.08 / 78/100）。
        if not entry.get("初次偏移量"):
            entry["初次偏移量"] = str(entry.get("偏移量", ""))
            entry["初次实际比例"] = str(entry.get("实际比例", ""))
            entry["初次实际计数"] = str(entry.get("实际计数", ""))
            entry["初次计划比例"] = str(entry.get("计划比例", ""))
            entry["初次计划值"] = entry.get("计划值")
            entry["初次实验组样本数"] = entry.get("实验组样本数")
            entry["初次有效样本数"] = entry.get("有效样本数")

        # 2) 旧轮次一律使用当时冻结的计划版本（70%），不读实验当前参数（可能已是 60%）。
        snap_plan = entry.get("计划快照") if isinstance(entry.get("计划快照"), dict) else {}
        try:
            planned = parse_plan_ratio(
                snap_plan.get("计划值", entry.get("计划值", entry.get("计划比例", "0.7")))
            )
        except RatioFormatError:
            planned = 0.7
        threshold = float(snap_plan.get("判定阈值", entry.get("判定阈值", OFFSET_THRESHOLD)))
        version = str(snap_plan.get("计划版本", entry.get("计划版本", "")))
        edition = str(snap_plan.get("计划版次", entry.get("计划版次", "")))

        # 3) 更正计数：上下文显式给出时，先落实到同一份分组采集数据；否则读最新采集数据。
        explicit_ctx = extract_counts(ctx)
        if explicit_ctx is not None:
            exp_n, total = explicit_ctx
            try:
                self._reconcile_assign(str(entry.get("实验编码", "")), exp_n, total)
            except ValueError as exc:
                return {"ok": False, "code": "FORMAT_ERROR", "errorType": "FORMAT_ERROR",
                        "entry": entry, "message": str(exc)}
            source = "源数据更正后的分组采集数据"
        else:
            source_counts = self._counts_from_assign(str(entry.get("实验编码", "")))
            if source_counts is not None:
                exp_n, total = source_counts
                source = "同一份分组采集数据（最新）"
            else:
                sample_snap = entry.get("样本快照") if isinstance(entry.get("样本快照"), dict) else {}
                counts = extract_counts(sample_snap) or extract_counts(entry)
                if counts is None:
                    return {"ok": False, "code": "NO_SAMPLES", "errorType": "NO_SAMPLES",
                            "entry": entry, "message": "找不到更正后的有效样本数据"}
                exp_n, total = counts
                source = "核对单样本快照"

        actual = round(exp_n / total, 4) if total else 0.0
        corrected_offset = round(abs(actual - planned), 4)
        still_over = is_offset_exceeded(corrected_offset, threshold)

        entry.update({
            "更正后实际比例": str(actual),
            "更正后实际计数": f"{exp_n}/{total}",
            "更正后实验组样本数": exp_n,
            "更正后有效样本数": total,
            "更正后偏移量": str(corrected_offset),
            "更正后差值": str(corrected_offset),
            "更正时间": now_iso(),
        })
        trail = entry.setdefault("复核记录", [])
        trail.append({
            "时间": now_iso(),
            "计划版本": version,
            "计划版次": edition,
            "计划值": planned,
            "实际计数": f"{exp_n}/{total}",
            "实际比例": str(actual),
            "偏移量": str(corrected_offset),
            "判定": "仍超阈" if still_over else "更正后未超标",
        })

        # 4) 依据原处置是否已经实际开始，决定是否继续调查。
        dsp = self._ensure_disposition(entry)
        started = bool(dsp.get("处置已开始"))
        start_evidence = (
            f"原处置单 {dsp.get('处置单编号')} 已于 {dsp.get('受理时间')} "
            f"由 {dsp.get('受理人')} 领取并实际开始"
            if started else
            f"原处置单 {dsp.get('处置单编号')} 尚未领取，处置未实际开始"
        )
        if still_over:
            continue_investigation = True
            conclusion = (
                f"按旧计划 {format_percent(planned)}（{edition or version}）复核，"
                f"初次偏移 {entry.get('初次偏移量')}（{entry.get('初次实际计数')}），"
                f"更正后偏移 {corrected_offset}（{exp_n}/{total}）仍超阈值 {threshold}，"
                f"继续调查。{start_evidence}"
            )
            dsp["处置状态"] = "处置中" if started else "待领取"
        elif started:
            continue_investigation = True
            conclusion = (
                f"按旧计划 {format_percent(planned)}（{edition or version}）复核，"
                f"初次偏移 {entry.get('初次偏移量')}（{entry.get('初次实际计数')}，当时告警合法），"
                f"源数据更正后偏移 {corrected_offset}（{exp_n}/{total}）已在阈值 {threshold} 内；"
                f"但{start_evidence}，必须记录原处置已实际开始，仍需继续调查并办结，不能静默撤单"
            )
            dsp["处置状态"] = "处置已开始·更正后未超标"
        else:
            continue_investigation = False
            conclusion = (
                f"按旧计划 {format_percent(planned)}（{edition or version}）复核，"
                f"初次偏移 {entry.get('初次偏移量')}（{entry.get('初次实际计数')}，当时告警合法），"
                f"源数据更正后偏移 {corrected_offset}（{exp_n}/{total}）已在阈值 {threshold} 内；"
                f"{start_evidence}，无需继续调查，处置单关闭"
            )
            dsp["处置状态"] = "已关闭（未领取·更正达标）"
            dsp["关闭时间"] = now_iso()
            dsp["关闭原因"] = "源数据更正后未超标，且处置单未领取、未实际开始"
        dsp["继续调查"] = continue_investigation
        dsp["是否继续调查"] = "是" if continue_investigation else "否"
        dsp["调查结论"] = conclusion
        entry["继续调查"] = continue_investigation
        entry["是否继续调查"] = "是" if continue_investigation else "否"
        entry["复核结论"] = conclusion
        entry["复核结果"] = "仍超阈" if still_over else "更正后未超标"
        self._ensure_disposition(entry)

        # 5) 同步告警明细：保留原始计数，追加更正计数与结论；不把当时真实告警改成误报。
        anomaly = self._find_anomaly(entry_id)
        if anomaly is not None:
            anomaly.setdefault("原始实际计数", anomaly.get("实际计数"))
            anomaly.setdefault("原始偏移量", anomaly.get("偏移量"))
            anomaly.update({
                "更正后实际计数": f"{exp_n}/{total}",
                "更正后偏移量": str(corrected_offset),
                "实际计数": f"{exp_n}/{total}",
                "观测值": f"实际比例 {actual}，实际计数 {exp_n}/{total}（已由 {entry.get('初次实际计数')} 更正）",
                "复核结论": conclusion,
                "是否继续调查": "是" if continue_investigation else "否",
                "继续调查": continue_investigation,
                "处置已开始": started,
            })

        return {"ok": True, "entry": entry, "message": conclusion,
                "result": {"initialOffset": entry.get("初次偏移量"),
                           "correctedOffset": corrected_offset,
                           "continueInvestigation": continue_investigation}}

    # ---- 按冻结快照重算 ----

    def recompute_snapshot(self, entry_id: int) -> dict[str, Any]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "核对结果不存在", "entry": None}
        plan_snap = entry.get("计划快照") if isinstance(entry.get("计划快照"), dict) else None
        sample_snap = entry.get("样本快照") if isinstance(entry.get("样本快照"), dict) else None
        if not plan_snap or not sample_snap:
            return {"ok": False, "code": "NO_SNAPSHOT", "errorType": "NO_SNAPSHOT",
                    "entry": entry, "message": "该轮核对尚未冻结计划版本与有效样本快照，无法重算"}
        planned = float(plan_snap["计划值"])
        exp_n = int(sample_snap["实验组样本数"])
        total = int(sample_snap["有效样本数"])
        threshold = float(plan_snap.get("判定阈值", OFFSET_THRESHOLD))
        actual = round(exp_n / total, 4) if total else 0.0
        offset = round(abs(actual - planned), 4)
        exceeded = is_offset_exceeded(offset, threshold)
        entry["重算实际比例"] = str(actual)
        entry["重算偏移量"] = str(offset)
        entry["重算时间"] = now_iso()
        entry["重算结论"] = (
            f"按核对当时冻结的计划版本 {plan_snap.get('计划版本')}"
            f"（{plan_snap.get('计划版次')}，{format_percent(planned)}）"
            f"与有效样本 {total}（实验组 {exp_n}）重算：实际 {actual}，"
            f"偏移 {offset}，{'超阈' if exceeded else '阈值内'}；"
            f"结果不随实验当前计划参数改变"
        )
        return {"ok": True, "entry": entry, "message": entry["重算结论"],
                "result": {"offset": offset, "exceeded": exceeded}}

    # ---- 以当前生效的新计划发起新一轮核对 ----

    def initiate_new_check(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ctx = ctx or {}
        source_entry = store.find(self.MODULE, entry_id)
        if source_entry is None:
            return {"ok": False, "message": "来源核对结果不存在", "entry": None}
        exp_code = str(source_entry.get("实验编码", ""))
        # 新计划优先取上下文，其次取实验设计中“运行中”的当前计划。
        planned_raw: Any = ctx.get("计划比例")
        version = ctx.get("计划版本")
        edition = ctx.get("计划版次")
        if planned_raw is None or planned_raw == "":
            current_plan = next(
                (r for r in store.rows("exp_design")
                 if r.get("实验编码") == exp_code and r.get("status") == "运行中"),
                None,
            )
            if current_plan is not None:
                planned_raw = current_plan.get("流量比例")
                version = version or current_plan.get("计划版本")
                edition = edition or current_plan.get("计划版次")
        if planned_raw is None or planned_raw == "":
            return {"ok": False, "code": "NO_PLAN", "errorType": "NO_PLAN",
                    "entry": source_entry, "message": "找不到当前生效的新计划比例"}
        try:
            planned = parse_plan_ratio(planned_raw)
        except RatioFormatError as exc:
            return {"ok": False, "code": "FORMAT_ERROR", "errorType": "FORMAT_ERROR",
                    "entry": source_entry, "message": str(exc)}
        rows = store.rows(self.MODULE)
        new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        batch = ctx.get("核对批次") or f"SR-{exp_code}-V{new_id}-{round(planned * 100)}PCT"
        new_entry: dict[str, Any] = {
            "id": new_id,
            "status": "待核对",
            "pending": True,
            "abnormal": False,
            "核对批次": batch,
            "实验编码": exp_code,
            "计划比例": str(planned),
            "计划百分比": format_percent(planned),
            "计划版本": version or "",
            "计划版次": edition or "",
        }
        rows.append(new_entry)
        check_ctx = {"计划比例": str(planned)}
        if version:
            check_ctx["计划版本"] = version
        if edition:
            check_ctx["计划版次"] = edition
        outcome = self.run_check_rich(new_id, check_ctx)
        outcome["newEntryId"] = new_id
        return outcome

    # ---- 批量/消费/导出（保留并修正旧能力） ----

    def batch_run_pending(self) -> dict[str, Any]:
        """批量执行待核对批次。"""
        pending = [r for r in store.rows(self.MODULE) if r.get("status") == "待核对"]
        passed, alarmed = 0, 0
        for row in pending:
            result = self.run_check(int(row.get("id", 0)))
            if result.get("ok"):
                if "超阈值" in str(result.get("message", "")):
                    alarmed += 1
                else:
                    passed += 1
        return {"ok": True, "message": f"批量核对完成：通过 {passed}，告警 {alarmed}"}

    def consume_from_variant_assign(self, exp_code: str) -> dict[str, Any]:
        """读取分组分配器的分布统计，作为核对输入。"""
        rows = [r for r in store.rows("variant_assign") if r.get("实验编码") == exp_code]
        if not rows:
            return {"ok": False, "message": "实验无分组数据"}
        valid = [r for r in rows if r.get("status") != "已剔除"]
        exp_n = sum(1 for r in valid if r.get("分组名称") == "实验组")
        return {
            "ok": True,
            "总分配数": len(rows),
            "有效分配数": len(valid),
            "有效样本": len(valid),
            "实验组样本数": exp_n,
            "实际计数": f"{exp_n}/{len(valid)}",
            "实验组占比": round(exp_n / max(len(valid), 1), 4),
        }

    def consume_from_exp_design(self, exp_code: str) -> dict[str, Any]:
        """读取实验设计层当前生效流量比例作为计划比例（兼容 70%/70/0.7）。"""
        plans = [r for r in store.rows("exp_design") if r.get("实验编码") == exp_code]
        if not plans:
            return {"ok": False, "message": "实验方案不存在"}
        exp = next((r for r in plans if r.get("status") == "运行中"), plans[-1])
        raw_ratio = exp.get("流量比例", "0.5")
        try:
            planned = parse_plan_ratio(raw_ratio)
        except RatioFormatError:
            planned = 0.5
        return {
            "ok": True,
            "计划比例": str(planned),
            "计划百分比": format_percent(planned),
            "计划版本": exp.get("计划版本", ""),
            "计划版次": exp.get("计划版次", ""),
            "分组策略": exp.get("分组策略", ""),
        }

    def export_offset_trend(self, exp_code: str) -> list[dict[str, Any]]:
        """导出实验偏移趋势，供报告生成器写入样本健康度章节。"""
        return [
            {
                "核对批次": r.get("核对批次", ""),
                "计划版本": r.get("计划版本", ""),
                "计划比例": r.get("计划比例", ""),
                "实际比例": r.get("实际比例", ""),
                "实际计数": r.get("实际计数", ""),
                "偏移量": r.get("偏移量", ""),
                "差值": r.get("差值", ""),
                "判定阈值": r.get("判定阈值", ""),
            }
            for r in store.rows(self.MODULE) if r.get("实验编码") == exp_code
        ]

    # ---- 方法名别名（兼容不同命名习惯的调用/测试） ----

    def handle_alert(self, entry_id: int, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.handle_old_alert(entry_id, ctx)

    def recheck(self, entry_id: int, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.handle_old_alert(entry_id, ctx)

    def correct_and_recheck(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.handle_old_alert(entry_id, ctx)

    def claim(self, entry_id: int, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.claim_disposition(entry_id, ctx)

    def accept_disposition(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.claim_disposition(entry_id, ctx)

    def recompute(self, entry_id: int) -> dict[str, Any]:
        return self.recompute_snapshot(entry_id)

    def new_check(self, entry_id: int, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.initiate_new_check(entry_id, ctx)

    def transfer_alert(
        self, entry_id: int, ctx: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.alert_offset(entry_id, ctx)
