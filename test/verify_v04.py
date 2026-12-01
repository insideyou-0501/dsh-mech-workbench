#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v0.4 读图链路离线自测（不联网、不依赖视觉引擎）。

覆盖方案第 13 节的回归用例骨架（A/B/C/D 中不依赖真实模型的部分）：

* audit.py：附录 B 转写、错误归属（sigma_y 与 tau_xy 同值）、干净题图、OCR 双向差集；
* reproject.py：合成图上画三个 bbox 并出图；
* ocr_whitelist.py：有 tesseract 时出条目，没有时 ``skipped: true``；
* 每个脚本的 ``--spec-json`` 契约与 ``ok`` 字段。

用法::

    python test/verify_v04.py
"""

import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")

PASSED = []
FAILED = []


def workdir(name):
    """测试产物落到工作区内的 .test-tmp，不往系统临时目录写（受限沙箱会拒写子目录）。"""
    base = os.path.join(ROOT, ".test-tmp")
    path = os.path.join(base, "%s-%d" % (name, int(time.time() * 1000)))
    os.makedirs(path, exist_ok=True)
    return path


def call(script, spec, timeout=120):
    """按 runScript 的契约调用脚本：临时 spec 文件 + JSON stdout。"""
    path = os.path.join(workdir("spec"), "spec.json")
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(spec, handle, ensure_ascii=False)
        proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), "--spec", path],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
        text = (proc.stdout or "").strip()
        if not text:
            raise AssertionError("%s 没有输出 JSON（退出码 %s，stderr：%s）"
                                 % (script, proc.returncode, (proc.stderr or "")[:400]))
        return json.loads(text), proc
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

def check(name, condition, detail=""):
    if condition:
        PASSED.append(name)
        print("  PASS  %s" % name)
    else:
        FAILED.append("%s %s" % (name, detail))
        print("  FAIL  %s %s" % (name, detail))


def types_of(result):
    return {item.get("type") for item in result.get("flags", [])}


def confirms_of(result):
    return {item.get("evidence") for item in result.get("must_confirm", [])}


# 附录 B：期望的 v2 转写（50 只出现一次，角度置信 0.6）
CASE_A = {
    "schema_version": 2,
    "subject": {"name": "材料力学", "confidence": 0.95},
    "texts": [
        {"id": "t1", "text": "80 MPa", "bbox": [0.20, 0.42, 0.34, 0.47], "attached_to": "arrow#a1"},
        {"id": "t3", "text": "50 MPa", "bbox": [0.52, 0.29, 0.66, 0.34], "attached_to": "arrow#a3"},
        {"id": "t5", "text": "60°", "bbox": [0.38, 0.33, 0.46, 0.38]},
    ],
    "angles": [{"value": 60, "vertex": [0.41, 0.36], "side_a": "l1", "side_b": "l2",
                "candidates": ["截面与水平线", "法线与水平线"], "picked": 0, "confidence": 0.6}],
    "quantities": [
        {"symbol": "sigma_x", "value": 80, "unit": "MPa", "evidence": "t1"},
        {"symbol": "sigma_alpha", "value": 50, "unit": "MPa", "evidence": "t3"},
    ],
    "low_confidence": [{"field": "angles[0].picked", "at": "左上角 60°",
                        "why": "弧线起点被边框遮挡"}],
    "unreadable": [],
    "flags": [],
}

# 真实失效的那一版：glm 把斜面上的 50 同时归给 sigma_y 与 tau_xy
CASE_B = {
    "schema_version": 2,
    "subject": {"name": "材料力学", "confidence": 1.0},
    "texts": [
        {"id": "t1", "text": "80 MPa", "bbox": [0.20, 0.42, 0.34, 0.47]},
        {"id": "t3", "text": "50 MPa", "bbox": [0.52, 0.29, 0.66, 0.34]},
        {"id": "t4", "text": "50 MPa", "bbox": [0.44, 0.65, 0.58, 0.70]},
    ],
    "quantities": [
        {"symbol": "sigma_x", "value": 80, "unit": "MPa", "evidence": "t1"},
        {"symbol": "sigma_y", "value": 50, "unit": "MPa", "evidence": "t3"},
        {"symbol": "tau_xy", "value": 50, "unit": "MPa", "evidence": "t4"},
    ],
    "low_confidence": [],
    "unreadable": [],
    "flags": [],
}

# 干净题图：简支梁，P=10 kN、L=4 m、R_A=R_B=5 kN
CASE_C = {
    "schema_version": 2,
    "subject": {"name": "材料力学", "confidence": 0.9},
    "texts": [
        {"id": "t1", "text": "P = 10 kN", "bbox": [0.40, 0.20, 0.60, 0.26]},
        {"id": "t2", "text": "L = 4 m", "bbox": [0.20, 0.70, 0.80, 0.76]},
        {"id": "t3", "text": "R_A = 5 kN", "bbox": [0.10, 0.50, 0.24, 0.56]},
        {"id": "t4", "text": "R_B = 5 kN", "bbox": [0.76, 0.50, 0.90, 0.56]},
    ],
    "quantities": [
        {"symbol": "P", "value": 10, "unit": "kN", "evidence": "t1"},
        {"symbol": "L", "value": 4, "unit": "m", "evidence": "t2"},
        {"symbol": "R_A", "value": 5, "unit": "kN", "evidence": "t3"},
        {"symbol": "R_B", "value": 5, "unit": "kN", "evidence": "t4"},
    ],
    "low_confidence": [],
    "unreadable": [],
    "flags": [],
}


def test_audit():
    print("[audit.py]")

    result, _proc = call("audit.py", {
        "transcription": CASE_A, "flags": [], "ocr": None})
    check("A: 角度歧义被报出", "angle_ambiguity" in types_of(result), types_of(result))
    check("A: 没有误报重复值", "duplicate_value" not in types_of(result), types_of(result))
    check("A: 确认项含角度", "flags.angle_ambiguity" in confirms_of(result), confirms_of(result))
    check("A: OCR 缺失记为 skipped", any("ocr" in item for item in result.get("skipped", [])))

    result, _proc = call("audit.py", {"transcription": CASE_B, "flags": [], "ocr": None})
    check("B: 同值不同符号 → duplicate_value", "duplicate_value" in types_of(result),
          types_of(result))
    high = [item for item in result["must_confirm"] if item.get("severity") == "high"]
    check("B: 重复值确认项为 high", any("duplicate_value" in item.get("evidence", "") for item in high),
          high)
    check("B: 无低置信且置信 1.0 → overconfident",
          "overconfident" in types_of(result), types_of(result))

    result, _proc = call("audit.py", {"transcription": CASE_C, "flags": [], "ocr": None})
    check("C: 干净题不报重复值", "duplicate_value" not in types_of(result), types_of(result))
    check("C: 干净题不报 not_in_image", "not_in_image" not in types_of(result), types_of(result))
    check("C: 干净题无 high 确认项",
          not [item for item in result["must_confirm"] if item.get("severity") == "high"],
          result["must_confirm"])

    # OCR 双向差集
    ocr = [{"text": "10", "bbox": [0.40, 0.20, 0.60, 0.26]},
           {"text": "4", "bbox": [0.20, 0.70, 0.80, 0.76]},
           {"text": "5", "bbox": [0.10, 0.50, 0.24, 0.56]},
           {"text": "90", "bbox": [0.30, 0.80, 0.40, 0.86]}]
    result, _proc = call("audit.py", {"transcription": CASE_C, "flags": [], "ocr": ocr})
    check("OCR: 图上有、转写没用 → ocr_not_transcribed",
          "ocr_not_transcribed" in types_of(result), types_of(result))
    check("OCR: 90 进了确认项",
          any("90" in item.get("question", "") for item in result["must_confirm"]),
          result["must_confirm"])

    # 转写有、图上没有（疑似补全）
    result, _proc = call("audit.py", {
        "transcription": CASE_C, "flags": [], "ocr": ocr[:3]})
    check("OCR: 转写 10 在图中检出，不误报", "not_in_image" not in types_of(result),
          types_of(result))

    # 弱模型 flags 透传
    result, _proc = call("audit.py", {
        "transcription": None,
        "flags": [{"type": "missing_arrow", "at": [0.36, 0.55, 0.64, 0.75],
                   "note": "上下表面未发现正应力箭头"}],
        "ocr": None})
    check("模型 flags: missing_arrow 透传",
          any(item.get("source") == "vision" for item in result["flags"]), result["flags"])
    check("模型 flags: 生成 high 确认项",
          any(item.get("severity") == "high" for item in result["must_confirm"]),
          result["must_confirm"])


def make_sample_image(path, width=1200, height=800):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (width, height), (250, 250, 246))
    draw = ImageDraw.Draw(image)
    draw.rectangle([int(width * 0.36), int(height * 0.28),
                    int(width * 0.62), int(height * 0.62)],
                   outline=(40, 40, 40), width=4)
    draw.line([int(width * 0.36), int(height * 0.28), int(width * 0.62), int(height * 0.30)],
              fill=(40, 40, 40), width=4)
    image.save(path, "PNG")


def test_reproject():
    print("[reproject.py]")
    try:
        from PIL import Image  # noqa: F401
    except Exception:
        check("reproject: 缺少 Pillow，跳过", False, "PIL 不可用")
        return
    tmp = workdir("reproject")
    src = os.path.join(tmp, "sample.png")
    out = os.path.join(tmp, "sample-annotated.png")
    make_sample_image(src)
    result, _proc = call("reproject.py", {
        "src": src,
        "items": [
            {"bbox": [0.20, 0.42, 0.34, 0.47], "label": "t1: 80 MPa", "color": "green"},
            {"bbox": [0.52, 0.29, 0.66, 0.34], "label": "t2: 50 MPa", "color": "yellow"},
            {"bbox": [0.55, 0.32, 0.60, 0.36], "label": "τ（无数字）", "color": "red"},
            {"bbox": [1.2, -0.3, 1.4, 1.9], "label": "完全越界框", "color": "red"},
            {"bbox": [-0.1, 0.10, 0.20, 0.20], "label": "部分越界框", "color": "blue"},
        ],
        "out": out,
        "legend": True,
    })
    check("reproject: ok", result.get("ok") is True, result)
    check("reproject: 图片已生成", os.path.isfile(out), out)
    check("reproject: 完全在图外的框被跳过", result.get("count") == 4, result.get("count"))
    check("reproject: 跳过项有中文说明", len(result.get("skipped", [])) == 1, result.get("skipped"))
    colors = result.get("colors", {})
    check("reproject: 颜色统计",
          colors.get("green") == 1 and colors.get("yellow") == 1
          and colors.get("red") == 1 and colors.get("blue") == 1,
          colors)

    result, _proc = call("reproject.py", {"src": os.path.join(tmp, "missing.png"), "items": []})
    check("reproject: 图片不存在时 ok=false", result.get("ok") is False, result)


def test_ocr():
    print("[ocr_whitelist.py]")
    tmp = workdir("ocr")
    src = os.path.join(tmp, "sample.png")
    try:
        make_sample_image(src)
    except Exception as exc:
        check("ocr: 合成图失败", False, str(exc))
        return
    result, _proc = call("ocr_whitelist.py", {"src": src})
    check("ocr: ok", result.get("ok") is True, result)
    if result.get("skipped"):
        check("ocr: 缺失依赖时 skipped=true", result.get("skipped") is True, result)
        check("ocr: 缺失依赖时 items 为空", result.get("items") == [], result)
    else:
        check("ocr: 有依赖时给出 engine", bool(result.get("engine")), result)


def test_spec_json_contract():
    print("[CLI 契约]")
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py"), "--spec-json",
                           json.dumps({"transcription": None, "flags": [], "ocr": None})],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    check("audit: --spec-json 可用", proc.returncode == 0 and '"ok": true' in proc.stdout,
          proc.stdout[:200])

    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py"), "--spec", "no-such.json"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    check("audit: 缺文件时给出中文可读错误", "spec 文件不存在" in proc.stdout, proc.stdout[:200])


def main():
    print("dsh-mech-workbench v0.4 离线自测")
    test_audit()
    test_reproject()
    test_ocr()
    test_spec_json_contract()
    print()
    print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))
    for item in FAILED:
        print("  × %s" % item)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    raise SystemExit(main())