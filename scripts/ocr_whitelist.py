#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""OCR 数值白名单：给「转写里的数字」找一个零幻觉的对照源。

v0.4 读图链路的一环，定位是**可选的零幻觉第二读者**：它只会认字，不会解释，
所以非常适合回答「图上到底有没有这个数」这种封闭问题。它不替代主模型读图。

依赖探测顺序（对应方案 10.1）::

    1. 系统命令 ``tesseract``（用 ``--psm 11 tsv`` 拿 word 级 bbox）
    2. Python 包 ``pytesseract``
    3. 都没有 → ``skipped: true``，不报错、不阻断主流程

输入（``--spec <json 文件>`` 或 ``--spec-json '<json>'``）::

    {"src": "mech-images/timu-processed.png", "lang": "chi_sim+eng"}

输出::

    {"ok": true, "items": [{"text": "80", "bbox": [0.21,0.41,0.33,0.47], "conf": 0.93}],
     "skipped": false, "engine": "tesseract"}

只保留含数字或常见单位（MPa / kN / N / mm / m / ° …）的 token；
希腊字母不参与白名单（OCR 识别率低，参与只会制造误报）。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

try:  # 与其它脚本保持一致：Windows 下 stdout 默认是 GBK，会把中文写坏
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

try:
    from PIL import Image
except Exception:
    Image = None

# 常见单位片段（小写比较）。带数字的 token 一律保留，这里只用于「纯单位」的情况。
UNIT_HINTS = ("mpa", "kpa", "gpa", "pa", "kn", "n·m", "kn·m", "n", "nm",
              "mm", "cm", "dm", "m", "%", "°", "度", "rad", "t", "kg", "hz", "v", "a", "w")

# tesseract 在 Windows 上的常见安装位置（PATH 里没有时兜底）
WINDOWS_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
]


def emit(obj, code=0):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


def fail(message):
    return emit({"ok": False, "error": str(message)}, 1)


def log(message):
    try:
        sys.stderr.write("[ocr] %s\n" % message)
    except Exception:
        pass


def find_tesseract():
    """返回可执行文件路径，找不到返回 None。"""
    found = shutil.which("tesseract")
    if found:
        return found
    for path in WINDOWS_PATHS:
        if path and os.path.isfile(path):
            return path
    return None


def image_size(path):
    """图片像素尺寸（用于把像素 bbox 归一化）。"""
    if Image is None:
        return None
    try:
        with Image.open(path) as image:
            return image.width, image.height
    except Exception:
        return None


def keep_token(text):
    """只保留含数字、或本身就是常见单位的 token。"""
    raw = str(text or "").strip()
    if not raw:
        return False
    if any(ch.isdigit() for ch in raw):
        return True
    lowered = raw.lower().replace(" ", "")
    for hint in UNIT_HINTS:
        if lowered == hint or lowered in (hint + "pa",):
            return True
    return False


def normalize_box(left, top, width, height, size):
    """像素 bbox → 0–1 归一化 bbox；没有图尺寸时退化为相对 tesseract 页面尺寸。"""
    left = float(left)
    top = float(top)
    width = float(width)
    height = float(height)
    if size:
        page_w, page_h = size
    else:
        page_w, page_h = left + width, top + height
    if page_w <= 0 or page_h <= 0:
        return None
    x0 = max(0.0, min(1.0, left / page_w))
    y0 = max(0.0, min(1.0, top / page_h))
    x1 = max(0.0, min(1.0, (left + width) / page_w))
    y1 = max(0.0, min(1.0, (top + height) / page_h))
    if x1 - x0 <= 0 or y1 - y0 <= 0:
        return None
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def run_tesseract_cli(exe, src, lang):
    """用命令行 tesseract 取 word 级 TSV。输出写文件，避免管道在受限沙箱里被拒。"""
    fd, base = tempfile.mkstemp(prefix="dsh-ocr-")
    os.close(fd)
    tsv_path = base + ".tsv"
    try:
        command = [exe, src, base, "--psm", "11", "tsv"]
        if lang:
            command = [exe, src, base, "-l", lang, "--psm", "11", "tsv"]
        logs = open(base + ".log", "w", encoding="utf-8", errors="replace")
        try:
            proc = subprocess.run(command, stdout=logs, stderr=subprocess.STDOUT,
                                  timeout=120, check=False)
        finally:
            logs.close()
        if not os.path.isfile(tsv_path):
            return None, "tesseract 没有生成 TSV（退出码 %s）" % proc.returncode

        size = image_size(src)
        items = []
        with open(tsv_path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
        header = None
        for line in lines:
            if not line.strip():
                continue
            cells = line.split("\t")
            if header is None:
                header = [cell.strip() for cell in cells]
                continue
            if len(cells) < len(header):
                cells += [""] * (len(header) - len(cells))
            row = dict(zip(header, cells))
            if str(row.get("level", "")).strip() not in ("4", "5"):
                continue
            text = str(row.get("text", "")).strip()
            if not keep_token(text):
                continue
            try:
                conf = float(row.get("conf", "-1"))
            except Exception:
                conf = -1.0
            if conf < 0:
                continue
            box = normalize_box(row.get("left", 0), row.get("top", 0),
                                row.get("width", 0), row.get("height", 0), size)
            if not box:
                continue
            items.append({"text": text, "bbox": box, "conf": round(min(1.0, conf / 100.0), 3)})
        return items, None
    finally:
        for path in (base, base + ".log", tsv_path):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except Exception:
                pass


def run_pytesseract(src, lang):
    """退路：pytesseract 包。"""
    try:
        import pytesseract  # type: ignore
    except Exception:
        return None, "未安装 pytesseract"
    if Image is None:
        return None, "缺少 Pillow"
    try:
        with Image.open(src) as image:
            size = (image.width, image.height)
            data = pytesseract.image_to_data(image, lang=lang or "eng",
                                             output_type=pytesseract.Output.DICT)
    except Exception as exc:
        return None, "pytesseract 调用失败：%s" % exc
    items = []
    count = len(data.get("text", []))
    for index in range(count):
        text = str(data["text"][index]).strip()
        if not keep_token(text):
            continue
        try:
            conf = float(data["conf"][index])
        except Exception:
            continue
        if conf < 0:
            continue
        box = normalize_box(data["left"][index], data["top"][index],
                            data["width"][index], data["height"][index], size)
        if not box:
            continue
        items.append({"text": text, "bbox": box, "conf": round(min(1.0, conf / 100.0), 3)})
    return items, None


def run(spec):
    src = spec.get("src") or spec.get("image") or spec.get("path")
    if not src:
        return fail("spec 缺少 src（要识别的图片路径）")
    if not os.path.isfile(src):
        return fail("图片不存在：%s" % src)

    lang = str(spec.get("lang") or "").strip()

    exe = find_tesseract()
    if exe:
        items, reason = run_tesseract_cli(exe, src, lang)
        if items is not None:
            return {
                "ok": True,
                "items": items,
                "skipped": False,
                "engine": "tesseract",
                "notes": [],
            }
        log("tesseract 失败：%s" % reason)
    else:
        items, reason = run_pytesseract(src, lang)
        if items is not None:
            return {
                "ok": True,
                "items": items,
                "skipped": False,
                "engine": "pytesseract",
                "notes": [],
            }
        log("pytesseract 不可用：%s" % reason)

    # 依赖缺失不是错误：整条 OCR 规则降级即可，主流程照常。
    return {
        "ok": True,
        "items": [],
        "skipped": True,
        "engine": None,
        "reason": "未找到可用的 OCR（系统命令 tesseract 与 Python 包 pytesseract 都不可用）；"
                  "本次跳过 OCR 数字白名单，其余审计照常",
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