#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""vision.py v0.4 降级路径自测：无视觉 key 时 audit / ocr_local 必须只降级不报错。"""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "vision.py")
WORK = os.path.join(ROOT, ".test-tmp")
EMPTY = os.path.join(WORK, "empty-home")

HIDE = ("GLM_API_KEY", "SILICONFLOW_API_KEY", "DEEPSEEK_API_KEY",
        "SENSENOVA_API_KEY", "GEMINI_API_KEY", "VISION_FALLBACKS")


def isolated_env():
    env = {key: value for key, value in os.environ.items() if key not in HIDE}
    os.makedirs(EMPTY, exist_ok=True)
    env.update({"HOME": EMPTY, "USERPROFILE": EMPTY, "APPDATA": EMPTY,
                "PYTHONIOENCODING": "utf-8"})
    return env


def run(spec, env):
    path = os.path.join(WORK, "vision-spec.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(spec, handle, ensure_ascii=False)
    proc = subprocess.run([sys.executable, SCRIPT, "--spec", path], env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.stdout.strip(), proc.returncode


def ensure_sample():
    """自包含：没有现成示例图就自己生成一张（纯 Pillow，不依赖别的测试）。"""
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, "vision-sample.png")
    if os.path.isfile(path):
        return path
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (240, 180), (250, 250, 246))
    draw = ImageDraw.Draw(image)
    for y in range(10, 170, 12):
        draw.line([20, y, 220, y], fill=(60, 60, 60), width=2)
    draw.rectangle([16, 16, 224, 164], outline=(30, 30, 30), width=3)
    image.save(path, "PNG")
    return path


def main():
    image = ensure_sample()

    env = isolated_env()
    failures = []

    out, code = run({"images": [image], "task": "audit", "timeout": 5}, env)
    data = json.loads(out)
    print("audit:", json.dumps(data, ensure_ascii=False)[:300])
    if not (data.get("ok") is True and data.get("degraded") is True
            and data.get("flags") == [] and "warning" in data):
        failures.append("audit 无 key 时应 ok=true/degraded=true/flags=[]/warning")

    out, code = run({"images": [image], "task": "ocr_local", "box": [0.3, 0.2, 0.7, 0.8]}, env)
    data = json.loads(out)
    print("ocr_local:", json.dumps(data, ensure_ascii=False)[:300])
    if not (data.get("ok") is True and data.get("degraded") is True
            and data.get("text") == "" and "warning" in data):
        failures.append("ocr_local 无 key 时应 ok=true/degraded=true/text=\"\"/warning")

    out, code = run({"images": [image], "task": "transcribe"}, env)
    data = json.loads(out)
    print("transcribe 无 key:", out[:200])
    if data.get("ok") is not False or "视觉引擎" not in str(data.get("error", "")):
        failures.append("transcribe 无 key 时应保持旧行为（ok=false + 可读错误）")

    out, code = run({"images": [image], "task": "bogus"}, env)
    data = json.loads(out)
    print("非法 task:", out[:200])
    if data.get("ok") is not False or "task" not in str(data.get("error", "")):
        failures.append("非法 task 应返回 ok=false + 中文错误")

    if failures:
        print("\n失败：")
        for item in failures:
            print("  ×", item)
        return 1
    print("\n全部降级路径符合预期")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())