#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""确定性规则审计：纯 Python、无模型、无第三方依赖。

v0.4 读图链路的一环。分工是明确的：

* 弱视觉模型只负责「举手」（``vision.py task=audit`` 报它看到的可疑点）；
* 凡是**能用规则判死**的东西一律在这里做，不消耗模型、结果可复现；
* 输出只是「这里可能有问题」，不下结论、不改写转写、不阻断主流程。

规则清单（对应方案 8.2）::

    1. duplicate_value   同一数值出现在 ≥2 个不同符号、不同位置上
    2. overconfident     没有任何低置信字段，却给出接近 1 的置信度
    3. no_evidence       数值没有位置证据（evidence 缺失或对应 bbox 缺失）
    4. no_unit           数值有量、但单位缺失（含 '-'、'—'、'无' 这类占位）
    5. angle_ambiguity   角度标注未定或置信不足
    6. ocr_not_transcribed / not_in_image   OCR 数字与转写数字的双向差集
    7. symbol_only       弱模型报「只有符号没有数值」，原样转成确认项
    8. missing_arrow     弱模型报「某面没有箭头」，原样转成确认项

输入（``--spec <json 文件>`` 或 ``--spec-json '<json>'``）::

    {
      "transcription": {... v2 转写，可为 null ...},
      "flags": [... vision.py task=audit 返回的 flags ...],
      "ocr": [{"text": "80", "bbox": [x0,y0,x1,y1]}, ...],
      "questions": ["自定义审计问题", ...]
    }

输出::

    {"ok": true, "flags": [...], "must_confirm": [...], "skipped": [...],
     "counts": {"quantities": 2, "texts": 6, "flags": 3}}

所有条目都带 ``severity``（high / warn / info），默认 warn；只提示、不阻断。
"""

import json
import os
import re
import sys

try:  # 与其它脚本保持一致：Windows 下 stdout 默认是 GBK，会把中文写坏
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")

# 视为「没写单位」的占位写法
MISSING_UNITS = {"", "-", "—", "–", "无", "null", "none", "?", "？", "未知"}

# 只在 OCR 里出现、不代表物理量的常见噪声词（页码、题号前缀等）
# 数值白名单：OCR 数字串至少 2 位才参与差集，避免把下标 1、2 误报
MIN_DIGITS = 2


# --------------------------------------------------------------------------- #
# 输出工具
# --------------------------------------------------------------------------- #
def emit(obj, code=0):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


def fail(message):
    return emit({"ok": False, "error": str(message)}, 1)


def log(message):
    try:
        sys.stderr.write("[audit] %s\n" % message)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def as_list(value):
    return value if isinstance(value, list) else []


def as_dict(value):
    return value if isinstance(value, dict) else {}


def round_box(box):
    """把 bbox 归一成 4 个 0–1 的浮点数；不合法返回 None。"""
    if not isinstance(box, (list, tuple)) or len(box) < 4:
        return None
    try:
        x0, y0, x1, y1 = (float(box[i]) for i in range(4))
    except Exception:
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    return [round(max(0.0, min(1.0, x0)), 4), round(max(0.0, min(1.0, y0)), 4),
            round(max(0.0, min(1.0, x1)), 4), round(max(0.0, min(1.0, y1)), 4)]


def number_of(value):
    """把任意写法归一成 float；拿不到数字返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except Exception:
            return None
    match = NUMBER_RE.search(str(value))
    if not match:
        return None
    try:
        return float(match.group(0))
    except Exception:
        return None


def number_key(value):
    """数值的比较键：去掉浮点尾巴（80.0 与 80 视为同一个数）。"""
    number = number_of(value)
    if number is None:
        return None
    return round(number, 6)


def digits_of(text):
    """抽出文本里的数字串（按出现顺序），用于 OCR 交叉核对。"""
    return NUMBER_RE.findall(str(text or ""))


def big_digits(text):
    """只保留 ≥2 位的数字串（含小数），避免下标与题号误报。"""
    out = []
    for raw in digits_of(text):
        digits = re.sub(r"\D", "", raw)
        if len(digits) >= MIN_DIGITS:
            out.append(raw)
    return out


def symbol_of(quantity):
    symbol = str(quantity.get("symbol") or quantity.get("quantity") or "").strip()
    return symbol or "未命名量"


def symbol_root(quantity):
    """符号的词根：R_A → R、sigma_x → sigma、τ_xy → τ。

    同一词根说明是同一个物理量的不同分量或不同位置，同值时不算归属错误。
    """
    symbol = symbol_of(quantity)
    head = symbol.split("_")[0].strip()
    match = re.match(r"[A-Za-z\u0370-\u03ff\u4e00-\u9fff]+", head)
    return (match.group(0) if match else head).lower()

def label_of(quantity):
    symbol = symbol_of(quantity)
    number = quantity.get("value")
    unit = str(quantity.get("unit") or "").strip()
    parts = symbol
    if number is not None and str(number).strip() != "":
        parts += "=%s" % number
    if unit and unit not in MISSING_UNITS:
        parts += " %s" % unit
    return parts


def where_of(bbox):
    """把 bbox 说成人能读的位置，用于确认项。"""
    box = round_box(bbox)
    if not box:
        return "位置未给出"
    x = (box[0] + box[2]) / 2
    y = (box[1] + box[3]) / 2
    horizontal = "左" if x < 0.33 else ("右" if x > 0.67 else "中")
    vertical = "上" if y < 0.33 else ("下" if y > 0.67 else "中")
    if horizontal == "中" and vertical == "中":
        name = "图中部"
    else:
        name = "%s%s部" % (vertical, horizontal)
    return "%s（bbox %.2f,%.2f,%.2f,%.2f）" % (name, box[0], box[1], box[2], box[3])


def text_index(transcription):
    """texts 的 id → text 对象；同时给出「文本里出现的数字」。"""
    index = {}
    for item in as_list(transcription.get("texts")):
        item = as_dict(item)
        key = str(item.get("id") or "").strip()
        if key:
            index[key] = item
    return index


def evidence_id(quantity):
    """evidence 允许写成 't1'、'text#t1' 或对象 {id: 't1'}。"""
    evidence = quantity.get("evidence")
    if isinstance(evidence, str) and evidence.strip():
        raw = evidence.strip()
        return raw.split("#")[-1] if "#" in raw else raw
    if isinstance(evidence, dict):
        raw = evidence.get("id") or evidence.get("ref")
        if isinstance(raw, str) and raw.strip():
            raw = raw.strip()
            return raw.split("#")[-1] if "#" in raw else raw
    return None


def evidence_bbox(quantity, texts):
    """数值的位置证据：优先 evidence 指向的 texts[].bbox，其次自身 bbox。"""
    key = evidence_id(quantity)
    if key and key in texts:
        box = round_box(texts[key].get("bbox"))
        if box:
            return box
    return round_box(quantity.get("bbox"))


# --------------------------------------------------------------------------- #
# 确认项
# --------------------------------------------------------------------------- #
def confirm(field, question, evidence, severity="warn", **extra):
    item = {
        "field": str(field or ""),
        "question": str(question or ""),
        "evidence": str(evidence or ""),
        "severity": severity if severity in ("high", "warn", "info") else "warn",
    }
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


SEVERITY_ORDER = {"high": 0, "warn": 1, "info": 2}


def sort_confirms(items):
    """按严重程度排：high → warn → info；同级保持生成顺序（稳定排序）。"""
    return sorted(items, key=lambda item: SEVERITY_ORDER.get(item.get("severity"), 1))


# --------------------------------------------------------------------------- #
# 规则实现
# --------------------------------------------------------------------------- #
def rule_duplicate_value(transcription, texts, flags, confirms):
    """同一数值出现在 ≥2 个不同符号、不同位置 → 很可能是归属错误。

    误报控制（方案 8.4）：

    * 只有「符号不同」且「证据位置不同（texts id 或 bbox 不同）」才报；
    * 同一位置的同一个数（同一处既写 MPa 又写符号）不算重复；
    * **符号词根相同的不报**：R_A 与 R_B、sigma_x 与 sigma_y 本来就常取同值，
      那是同一个物理量的不同分量/不同位置，不是归属错误。
    """
    buckets = {}
    for quantity in as_list(transcription.get("quantities")):
        quantity = as_dict(quantity)
        key = number_key(quantity.get("value"))
        if key is None:
            continue
        buckets.setdefault(key, []).append(quantity)

    for key, items in buckets.items():
        if len(items) < 2:
            continue
        symbols = {symbol_of(item) for item in items}
        if len(symbols) < 2:
            continue
        if len({symbol_root(item) for item in items}) < 2:
            continue
        positions = set()
        boxes = []
        for item in items:
            box = evidence_bbox(item, texts)
            if box:
                positions.add(tuple(box))
                boxes.append(box)
            elif evidence_id(item):
                positions.add(("evidence", evidence_id(item)))
        if len(positions) < 2:
            continue
        value_text = "%g" % key
        flags.append({
            "type": "duplicate_value",
            "value": value_text,
            "count": len(items),
            "symbols": sorted(symbols),
            "at": boxes,
            "severity": "warn",
            "source": "rule",
        })
        confirms.append(confirm(
            "、".join(sorted(symbols)),
            "数值 %s 在图中的 %d 处出现（分别标为 %s），它们各自属于哪个物理量？"
            % (value_text, len(items), "、".join(sorted(symbols))),
            "flags.duplicate_value（%s）" % value_text,
            "high",
            value=value_text,
            boxes=boxes,
        ))


def rule_overconfident(transcription, flags, confirms):
    """没有任何低置信、却给出 0.99+ 的置信度 → 对读图过于自信。"""
    lows = as_list(transcription.get("low_confidence"))
    if lows:
        return
    unreadable = as_list(transcription.get("unreadable"))
    if unreadable:
        return
    candidates = []
    subject = as_dict(transcription.get("subject"))
    candidates.append(subject.get("confidence"))
    for key in ("confidence", "overall_confidence"):
        candidates.append(transcription.get(key))
    for item in as_list(transcription.get("quantities")):
        candidates.append(as_dict(item).get("confidence"))
    top = None
    for value in candidates:
        try:
            number = float(value)
        except Exception:
            continue
        if top is None or number > top:
            top = number
    if top is None or top < 0.99:
        return
    flags.append({
        "type": "overconfident",
        "confidence": top,
        "severity": "info",
        "source": "rule",
    })
    confirms.append(confirm(
        "confidence",
        "转写给出了 %.2f 的置信度，但没有任何低置信字段；请自己再看一遍图，"
        "尤其核对数值与单位是否被完整拍入。" % top,
        "flags.overconfident",
        "info",
    ))


def rule_no_evidence(transcription, texts, flags, confirms):
    """每个数值都必须有位置证据；没有的进 must_confirm。"""
    for quantity in as_list(transcription.get("quantities")):
        quantity = as_dict(quantity)
        box = evidence_bbox(quantity, texts)
        if box:
            continue
        label = label_of(quantity)
        flags.append({
            "type": "no_evidence",
            "symbol": symbol_of(quantity),
            "value": quantity.get("value"),
            "severity": "warn",
            "source": "rule",
        })
        confirms.append(confirm(
            symbol_of(quantity),
            "%s 缺少位置证据（没有 bbox，或 evidence 指向的文字块不存在），请人工指认它在图上的位置。"
            % label,
            "flags.no_evidence",
            "warn",
        ))


def rule_no_unit(transcription, flags, confirms):
    """有数值、没单位（含 '-'、'—'、'无'）→ 需要确认单位是否被拍丢。"""
    for quantity in as_list(transcription.get("quantities")):
        quantity = as_dict(quantity)
        number = number_of(quantity.get("value"))
        if number is None:
            continue
        unit = str(quantity.get("unit") or "").strip()
        if unit.lower() not in MISSING_UNITS:
            continue
        symbol = symbol_of(quantity)
        flags.append({
            "type": "no_unit",
            "symbol": symbol,
            "value": quantity.get("value"),
            "severity": "warn",
            "source": "rule",
        })
        confirms.append(confirm(
            symbol,
            "%s 的数值 %g 没有单位，请确认图中单位（MPa / kN / mm …），不要按默认单位直接算。"
            % (symbol, number),
            "flags.no_unit",
            "warn",
        ))


def rule_angle(transcription, flags, confirms):
    """角度标注必须明确是哪个角；未定或低置信的进确认项。"""
    for index, angle in enumerate(as_list(transcription.get("angles"))):
        angle = as_dict(angle)
        picked = angle.get("picked")
        try:
            confidence = float(angle.get("confidence"))
        except Exception:
            confidence = None
        undecided = picked is None or (isinstance(picked, str) and not picked.strip())
        weak = confidence is not None and confidence < 0.7
        if not undecided and not weak:
            continue
        candidates = [str(item) for item in as_list(angle.get("candidates")) if str(item).strip()]
        value = angle.get("value")
        field = "angles[%d].picked" % index
        item = {
            "type": "angle_ambiguity",
            "value": value,
            "candidates": candidates,
            "severity": "warn",
            "source": "rule",
        }
        box = round_box(angle.get("at") or angle.get("vertex"))
        if box:
            item["at"] = box
        flags.append(item)
        angle_text = "%s°" % value if value is not None else "该角度"
        if candidates:
            question = ("%s 夹在哪两条线之间？候选：%s；请确认取哪一个再套公式。"
                        % (angle_text, "、".join(candidates)))
        else:
            question = "%s 是截面角还是法线角？请确认夹角的两条边。" % angle_text
        confirms.append(confirm(field, question, "flags.angle_ambiguity", "warn", value=value))


def ocr_values(ocr):
    """OCR 条目 → 数值集合（float）与 token 列表。"""
    values = set()
    tokens = []
    for item in as_list(ocr):
        item = as_dict(item)
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        tokens.append(item)
        for raw in big_digits(text):
            number = number_of(raw)
            if number is not None:
                values.add(round(number, 6))
    return values, tokens


def transcription_values(transcription):
    """转写里的数字集合：quantities 的 value + texts 里 ≥2 位的数字串。"""
    values = set()
    for quantity in as_list(transcription.get("quantities")):
        number = number_key(as_dict(quantity).get("value"))
        if number is None:
            continue
        digits = re.sub(r"\D", "", str(as_dict(quantity).get("value")))
        if len(digits) >= 1:
            values.add(number)
    for item in as_list(transcription.get("texts")):
        for raw in big_digits(as_dict(item).get("text")):
            number = number_of(raw)
            if number is not None:
                values.add(round(number, 6))
    return values


def rule_ocr_diff(transcription, ocr, flags, confirms, skipped):
    """OCR 与转写的双向差集。OCR 缺失或覆盖太弱时整条跳过并说明。"""
    ocr_set, tokens = ocr_values(ocr)
    if not tokens:
        skipped.append("ocr：没有可用的 OCR 条目（未安装 tesseract 或识别为空）")
        return
    if len(ocr_set) < 2:
        skipped.append("ocr：识别到的数字少于 2 个，覆盖不足，跳过差集比对")
        return

    transcribed = transcription_values(transcription)

    # 方向一：图上有、转写没用 → 可能漏读
    for value in sorted(ocr_set - transcribed):
        value_text = "%g" % value
        boxes = []
        for item in tokens:
            if any(number_of(raw) == value for raw in big_digits(as_dict(item).get("text"))):
                box = round_box(item.get("bbox"))
                if box:
                    boxes.append(box)
        flags.append({
            "type": "ocr_not_transcribed",
            "value": value_text,
            "at": boxes,
            "severity": "warn",
            "source": "ocr",
        })
        confirms.append(confirm(
            "value=%s" % value_text,
            "图中 OCR 检测到 %s，但转写没有使用这个数；是否漏读（或它只是题号/页码）？" % value_text,
            "flags.ocr_not_transcribed",
            "warn",
            value=value_text,
        ))

    # 方向二：转写有、图上没有 → 疑似补全（危险）
    for value in sorted(transcribed - ocr_set):
        digits = re.sub(r"\D", "", "%g" % value)
        if len(digits) < MIN_DIGITS:
            continue
        value_text = "%g" % value
        flags.append({
            "type": "not_in_image",
            "value": value_text,
            "severity": "warn",
            "source": "ocr",
        })
        confirms.append(confirm(
            "value=%s" % value_text,
            "转写里的 %s 未在图中检出（OCR 白名单差集）；若它来自记忆或补全，请删掉并按图重读。" % value_text,
            "flags.not_in_image",
            "high",
            value=value_text,
        ))


def copy_model_flags(raw_flags, confirms):
    """弱模型报的 flags 原样保留，并挑出需要人确认的几类生成确认项。"""
    flags = []
    for raw in as_list(raw_flags):
        raw = as_dict(raw)
        kind = str(raw.get("type") or "").strip()
        if not kind:
            continue
        item = dict(raw)
        # 模型给的 bbox 走一遍归一，坏坐标不留进结果
        at = item.get("at")
        box = None
        if isinstance(at, list) and len(at) == 4 and all(isinstance(v, (int, float)) for v in at):
            box = round_box(at)
            if box:
                item["at"] = box
        elif isinstance(at, list):
            boxes = [round_box(item_box) for item_box in at if isinstance(item_box, (list, tuple))]
            boxes = [item_box for item_box in boxes if item_box]
            if boxes:
                item["at"] = boxes
                box = boxes[0]
        elif isinstance(at, dict):
            box = round_box(at.get("bbox"))
            if box:
                item["at"] = box
        item.setdefault("severity", "warn")
        item["source"] = "vision"
        flags.append(item)

        where = where_of(box)
        if kind == "duplicate_value":
            value_text = str(item.get("value") or "").strip()
            count = item.get("count")
            question = "数值 %s 出现 %s 次，分别属于哪个量？" % (
                value_text or "?", count if count is not None else "多")
            confirms.append(confirm("value=%s" % (value_text or "?"), question,
                                    "flags.duplicate_value", "high", value=value_text))
        elif kind == "symbol_only":
            note = str(item.get("note") or "").strip()
            question = "%s 只有符号、没有数值，是否有数值未拍入？%s" % (
                where, ("（%s）" % note) if note else "")
            confirms.append(confirm("symbol", question, "flags.symbol_only", "warn"))
        elif kind == "missing_arrow":
            note = str(item.get("note") or "").strip()
            question = "%s 没发现应力或载荷箭头：是否确实为零（σ=0 / 无载荷）？%s" % (
                where, ("（%s）" % note) if note else "")
            confirms.append(confirm("stress_zero", question, "flags.missing_arrow", "high"))
        elif kind == "angle_ambiguity":
            candidates = [str(value) for value in as_list(item.get("candidates")) if str(value).strip()]
            question = "%s 的角度是截面角还是法线角？" % where
            if candidates:
                question += "候选：%s。" % "、".join(candidates)
            confirms.append(confirm("angle", question, "flags.angle_ambiguity", "warn"))
    return flags


def dedupe(items):
    """按（字段 + 问题）去重，保留先出现的那条。"""
    seen = set()
    out = []
    for item in items:
        key = (str(item.get("field") or ""), str(item.get("question") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def run(spec):
    transcription = as_dict(spec.get("transcription"))
    raw_flags = as_list(spec.get("flags"))
    ocr = as_list(spec.get("ocr"))
    questions = [str(item) for item in as_list(spec.get("questions")) if str(item).strip()]

    skipped = []
    flags = []
    confirms = []
    texts = text_index(transcription)

    # 模型报的 flags 先收进来（不依赖转写是否存在）
    flags.extend(copy_model_flags(raw_flags, confirms))

    rule_duplicate_value(transcription, texts, flags, confirms)
    rule_overconfident(transcription, flags, confirms)
    rule_no_evidence(transcription, texts, flags, confirms)
    rule_no_unit(transcription, flags, confirms)
    rule_angle(transcription, flags, confirms)
    if ocr:
        rule_ocr_diff(transcription, ocr, flags, confirms, skipped)
    else:
        skipped.append("ocr：未提供 OCR 条目，跳过数字白名单比对")

    confirms = dedupe(confirms)
    confirms = sort_confirms(confirms)

    return {
        "ok": True,
        "flags": flags,
        "must_confirm": confirms,
        "skipped": skipped,
        "questions": questions,
        "counts": {
            "quantities": len(as_list(transcription.get("quantities"))),
            "texts": len(as_list(transcription.get("texts"))),
            "angles": len(as_list(transcription.get("angles"))),
            "ocr": len(ocr),
            "flags": len(flags),
            "must_confirm": len(confirms),
        },
    }


def load_spec(argv):
    """解析 CLI：--spec / --spec-json 走通用契约。"""
    spec_path = None
    spec_json = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--spec":
            i += 1
            if i >= len(argv):
                raise ValueError("--spec 后面缺少文件路径")
            spec_path = argv[i]
        elif arg.startswith("--spec="):
            spec_path = arg.split("=", 1)[1]
        elif arg == "--spec-json":
            i += 1
            if i >= len(argv):
                raise ValueError("--spec-json 后面缺少 JSON 内容")
            spec_json = argv[i]
        elif arg.startswith("--spec-json="):
            spec_json = arg.split("=", 1)[1]
        else:
            raise ValueError("未知参数 %r" % arg)
        i += 1

    spec = {}
    if spec_json is not None:
        try:
            spec = json.loads(spec_json)
        except Exception as exc:
            raise ValueError("--spec-json 不是合法 JSON：%s" % exc)
    elif spec_path is not None:
        if not os.path.isfile(spec_path):
            raise ValueError("spec 文件不存在：%s" % spec_path)
        try:
            with open(spec_path, "r", encoding="utf-8-sig") as handle:
                spec = json.load(handle)
        except Exception as exc:
            raise ValueError("spec 文件解析失败：%s" % exc)

    if not isinstance(spec, dict):
        raise ValueError("spec 必须是一个 JSON 对象")
    return spec


def main(argv):
    try:
        spec = load_spec(argv)
    except Exception as exc:
        return fail(exc)
    try:
        result = run(spec)
    except Exception as exc:
        log("失败：%s" % exc)
        return fail(exc)
    return emit(result, 0)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))