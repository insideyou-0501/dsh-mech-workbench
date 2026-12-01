#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把转写里的 bbox 画回图像，生成一张「证据图」。

v0.4 读图链路的一环：主模型视觉能力强，但它需要**能指认的位置**，
而不是一段「第 2 行右边有个 50」。本脚本只做确定性绘制，不做任何判断：

* 绿框 = 高置信且有 evidence；黄框 = 低置信 / 角度未定；红框 = 规则或审计报出的可疑点；
* 框内标编号，右侧图例给出「编号 → 标签 → 来源」；
* 重叠的框按 y 排序后自动错位，避免完全互相遮盖；
* 图片打不开、没有可画条目时返回 ``ok: false``，由调用方降级，不阻断主流程。

输入（``--spec <json 文件>`` 或 ``--spec-json '<json>'``）::

    {
      "src": "mech-images/timu-processed.png",
      "items": [
        {"bbox": [0.22,0.42,0.34,0.46], "label": "t1: 80 MPa", "color": "green"},
        {"bbox": [0.55,0.32,0.60,0.36], "label": "τ（无数字）", "color": "red"}
      ],
      "out": "mech-images/timu-annotated.png",
      "legend": true,
      "transform": {"scale": [...], "rotate": 0, "perspective": false}
    }

输出::

    {"ok": true, "out": "...", "count": 2, "colors": {"green": 1, "red": 1},
     "width": 1600, "height": 900, "skipped": []}

``transform`` 目前只用于**说明**（例如旋转过的图会在图注里写明），
坐标换算始终以 ``src`` 的像素尺寸为准 —— 因为 bbox 的定义就是「相对返回给主模型的那张图」。
"""

import json
import os
import sys

try:  # 与其它脚本保持一致：Windows 下 stdout 默认是 GBK，会把中文写坏
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception as exc:  # 依赖缺失时也要给出可读原因
    Image = None
    ImageDraw = None
    ImageFont = None
    PIL_ERROR = str(exc)
else:
    PIL_ERROR = None


# 颜色约定（方案 9.3）：绿 = 高置信且有 evidence；黄 = 低置信/角度未定；红 = flag/疑似补全。
COLORS = {
    "green": (46, 160, 67),
    "yellow": (212, 160, 0),
    "red": (218, 54, 51),
    "orange": (219, 109, 40),
    "blue": (56, 132, 255),
    "gray": (128, 128, 128),
}

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def emit(obj, code=0):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


def fail(message):
    return emit({"ok": False, "reason": str(message)}, 1)


def log(message):
    try:
        sys.stderr.write("[reproject] %s\n" % message)
    except Exception:
        pass


def as_list(value):
    return value if isinstance(value, list) else []


def load_font(size):
    """挑一个能显示中文的字体；全都找不到时退回 Pillow 默认字体。"""
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        try:
            return ImageFont.load_default()
        except Exception:
            return None


def normalize_box(raw):
    """bbox 归一化到 0–1 并排序；不合法返回 None。"""
    if not isinstance(raw, (list, tuple)) or len(raw) < 4:
        return None
    try:
        x0, y0, x1, y1 = (float(raw[i]) for i in range(4))
    except Exception:
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    box = [max(0.0, min(1.0, x0)), max(0.0, min(1.0, y0)),
           max(0.0, min(1.0, x1)), max(0.0, min(1.0, y1))]
    # 完全落在图外、或被裁成零面积的框没有证据意义，直接丢掉
    if box[2] - box[0] < 0.002 or box[3] - box[1] < 0.002:
        return None
    return box


def prepare_items(raw_items, skipped):
    """整理条目：归一 bbox、定颜色、排序（按 y 再按 x）。

    合不住的条目（非对象、坐标非法、完全在图外）进 ``skipped``，不报错。
    """
    items = []
    for raw in as_list(raw_items):
        if not isinstance(raw, dict):
            skipped.append("条目不是对象，已跳过：%r" % (raw,))
            continue
        label = str(raw.get("label") or "").strip()
        box = normalize_box(raw.get("bbox") or raw.get("at"))
        if not box:
            skipped.append("bbox 缺失、不合法或完全在图外，已跳过：%s" % (label or raw.get("bbox")))
            continue
        color = str(raw.get("color") or raw.get("severity") or "").strip().lower()
        if color not in COLORS:
            color = "green"
        items.append({
            "bbox": box,
            "label": label or "未标注",
            "color": color,
            "source": str(raw.get("source") or "").strip(),
        })
    items.sort(key=lambda item: (round(item["bbox"][1], 3), round(item["bbox"][0], 3)))
    return items


def shift_overlaps(items):
    """按 y 排序后，把相邻且重叠的框各自向下错开 2 像素量级，避免完全遮盖。"""
    placed = []
    last = None
    for item in items:
        box = list(item["bbox"])
        if last is not None:
            same_row = abs(box[1] - last[1]) < 0.004
            overlap_x = not (box[2] < last[0] or box[0] > last[2])
            if same_row and overlap_x:
                offset = min(0.006, max(0.0, 1.0 - box[3]))
                box = [box[0], box[1] + offset, box[2], min(1.0, box[3] + offset)]
        placed.append([item, box])
        last = box
    return placed


def draw_annotation(base, items, legend=True):
    """在 base（RGBA）上叠加半透明框、编号与图例。"""
    width, height = base.size
    scale = max(0.6, min(width, height) / 900.0)
    font_size = max(12, int(16 * scale))
    small_size = max(10, int(12 * scale))
    font = load_font(font_size)
    small = load_font(small_size)

    box_width = 2 if width < 1400 else 3
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    placed = shift_overlaps(items)
    marked = []
    for index, (item, box) in enumerate(placed, start=1):
        color = COLORS[item["color"]]
        x0 = int(round(box[0] * width))
        y0 = int(round(box[1] * height))
        x1 = int(round(box[2] * width))
        y1 = int(round(box[3] * height))
        if x1 - x0 < 2:
            x1 = x0 + 2
        if y1 - y0 < 2:
            y1 = y0 + 2
        draw.rectangle([x0, y0, x1, y1], fill=color + (38,), outline=color + (255,), width=box_width)
        # 编号小标签贴在框左上角外侧，避免压住框里的数字
        tag_w = max(16, int(font_size * 1.1))
        tag_h = max(14, int(font_size * 1.25))
        tx = max(0, x0 - tag_w)
        ty = max(0, y0 - tag_h)
        draw.rectangle([tx, ty, tx + tag_w, ty + tag_h], fill=color + (235,))
        draw.text((tx + 3, ty + 1), str(index), font=small, fill=(255, 255, 255, 255))
        marked.append((index, item, color))

    base = Image.alpha_composite(base, overlay)

    if legend and marked:
        base = draw_legend(base, marked, font, small)
    return base, marked


def draw_legend(base, marked, font, small):
    """右侧（太窄则底部两列）画图例：编号 → 标签（过长截断）。"""
    width, height = base.size
    entries = []
    for index, item, color in marked:
        label = item["label"]
        if len(label) > 42:
            label = label[:41] + "…"
        entries.append((index, label, color, item.get("source") or ""))

    row_h = max(18, int(font.size * 1.55)) if hasattr(font, "size") else 20
    pad = 12
    header_h = row_h + pad
    side_min = 240
    # 图太宽或条目太多时放底部两列
    if width >= 1400 or len(entries) * row_h > height - header_h - pad:
        columns = 2
        per_col = max(1, (len(entries) + columns - 1) // columns)
        rows = per_col
        legend_w = width
        legend_h = header_h + rows * row_h + pad
        canvas = Image.new("RGBA", (width, height + legend_h), (255, 255, 255, 255))
        canvas.paste(base, (0, 0))
        draw = ImageDraw.Draw(canvas)
        draw.line([0, height, width, height], fill=(210, 210, 210, 255), width=2)
        col_w = width // columns
        for i, (index, label, color, source) in enumerate(entries):
            col = i // per_col
            row = i % per_col
            x = pad + col * col_w
            y = height + header_h + row * row_h
            draw.rectangle([x, y + 3, x + 12, y + row_h - 3], fill=color + (235,))
            draw.text((x + 18, y), "%d. %s" % (index, label), font=small, fill=(30, 30, 30, 255))
        draw.text((pad, height + 4), "证据图：框 = 转写中的位置证据或可疑点（颜色见图例右侧）",
                  font=small, fill=(80, 80, 80, 255))
        return canvas

    legend_w = max(side_min, int(width * 0.24))
    legend_w = min(legend_w, 420)
    canvas = Image.new("RGBA", (width + legend_w, height), (255, 255, 255, 255))
    canvas.paste(base, (0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.line([width, 0, width, height], fill=(210, 210, 210, 255), width=2)
    x = width + pad
    draw.text((x, 8), "证据图", font=font, fill=(30, 30, 30, 255))
    y = 8 + header_h
    for index, label, color, source in entries:
        if y + row_h > height - pad:
            break
        draw.rectangle([x, y + 3, x + 12, y + row_h - 3], fill=color + (235,))
        draw.text((x + 18, y), "%d. %s" % (index, label), font=small, fill=(30, 30, 30, 255))
        y += row_h
    return canvas


def run(spec):
    if Image is None:
        return fail("缺少 Pillow，无法生成证据图：%s" % PIL_ERROR)

    src = spec.get("src") or spec.get("image") or spec.get("path")
    if not src:
        return fail("spec 缺少 src（要标注的图片路径）")
    if not os.path.isfile(src):
        return fail("图片不存在：%s" % src)

    skipped = []
    items = prepare_items(spec.get("items") or spec.get("boxes"), skipped)
    if not items:
        return fail("没有可标注的 bbox 条目（items 为空或坐标不合法）：%s"
                    % ("；".join(skipped) if skipped else "items 未提供"))
    out = spec.get("out")
    if not out:
        root, ext = os.path.splitext(src)
        out = root + "-annotated" + (ext or ".png")
    out_dir = os.path.dirname(os.path.abspath(out))
    if out_dir and not os.path.isdir(out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as exc:
            return fail("输出目录无法创建：%s" % exc)

    try:
        with Image.open(src) as opened:
            opened.load()
            if opened.mode in ("RGBA", "LA"):
                base = opened.convert("RGBA")
            else:
                base = opened.convert("RGB").convert("RGBA")
    except Exception as exc:
        return fail("无法打开图片 %s：%s" % (src, exc))

    legend = spec.get("legend", True) is not False
    try:
        canvas, marked = draw_annotation(base, items, legend=legend)
    except Exception as exc:
        return fail("绘制证据图失败：%s" % exc)

    save_mode = spec.get("quantize")
    try:
        if save_mode is False:
            canvas.convert("RGB").save(out, "PNG")
        else:
            canvas.convert("RGB").save(out, "PNG", optimize=True)
    except Exception as exc:
        return fail("保存证据图失败：%s" % exc)

    colors = {}
    for _index, item, _color in marked:
        colors[item["color"]] = colors.get(item["color"], 0) + 1

    notes = []
    transform = spec.get("transform")
    if isinstance(transform, dict):
        rotate = transform.get("rotate")
        if isinstance(rotate, (int, float)) and abs(rotate) >= 0.5:
            notes.append("主图相对原图旋转了 %.1f°，bbox 已按主图像素绘制" % rotate)
        if transform.get("perspective"):
            notes.append("主图做过透视校正，bbox 已按主图像素绘制")

    width, height = canvas.size
    return {
        "ok": True,
        "out": out,
        "count": len(marked),
        "colors": colors,
        "width": width,
        "height": height,
        "notes": notes,
        "skipped": skipped,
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
    return emit(result, 0 if result.get("ok") else 1)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))