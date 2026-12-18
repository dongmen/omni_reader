"""Tesseract OCR 引擎挂载点（P2）。

本模块只做「创建 OCR 函数」这一件事，真实二进制路径可通过三种方式给出：

1. ``create_tesseract_ocr(tesseract_cmd=...)`` 显式传入；
2. 环境变量 ``OMNI_TESSERACT_CMD``；
3. 系统 PATH 中的 ``tesseract``。

设计约束：

* 模块 import 时**不**导入 pytesseract / 不探测二进制，确保在无 Tesseract 的
  机器上 import 不崩；
* 返回的 ``ocr_fn(image) -> list[dict]`` 与
  :func:`src.core.pdf_text_extractor.ocr_page_to_blocks` 的约定一致；
* 没有可用二进制或识别抛错时返回空列表并记录 warning，由上层走低置信度兜底，
  绝不把异常抛进 Qt 线程。
"""

from __future__ import annotations

import logging
import os
import shutil
from typing import Any, Callable

from src.constants import OCR_DEFAULT_DPI, OCR_DEFAULT_LANG

logger = logging.getLogger(__name__)


def _coerce_pil_image(image: Any) -> Any:
    """把 OCR 输入统一成 PIL.Image；PyMuPDF Pixmap / bytes 也支持。"""
    from PIL import Image

    if isinstance(image, Image.Image):
        return image

    if hasattr(image, "samples") and hasattr(image, "width") and hasattr(image, "height"):
        try:
            import fitz

            pixmap = image
            if pixmap.alpha:
                if pixmap.colorspace and pixmap.colorspace.n > 3:
                    pixmap = fitz.Pixmap(fitz.csRGB, pixmap, False)
                mode = "RGBA"
            else:
                if pixmap.colorspace and pixmap.colorspace.n > 3:
                    pixmap = fitz.Pixmap(fitz.csRGB, pixmap)
                mode = "RGB"
            return Image.frombytes(mode, (pixmap.width, pixmap.height), pixmap.samples)
        except Exception as exc:  # noqa: BLE001 - 退回 PNG bytes
            logger.warning("Pixmap 转 PIL 失败，改用 PNG bytes：%s", exc)
            return Image.open(__import__("io").BytesIO(image.tobytes("png"))).convert("RGB")

    if isinstance(image, (bytes, bytearray)):
        import io

        return Image.open(io.BytesIO(bytes(image))).convert("RGB")

    raise TypeError(f"不支持的 OCR 图像类型：{type(image)!r}")


def _join_words(previous: str, current: str) -> str:
    """英文单词之间补空格，中文直接拼接（与正文合并规则一致）。"""
    left = previous.rstrip()
    right = current.lstrip()
    if not left:
        return right
    if not right:
        return left
    if (
        left[-1].isascii()
        and left[-1].isalnum()
        and right[0].isascii()
        and right[0].isalnum()
    ):
        return left + " " + right
    return left + right


def create_tesseract_ocr(
    lang: str = OCR_DEFAULT_LANG,
    dpi: int = OCR_DEFAULT_DPI,
    tesseract_cmd: str | None = None,
) -> Callable[[Any], list[dict[str, Any]]]:
    """创建可注入的 Tesseract OCR 函数。

    返回的 callable 内部 lazy import pytesseract；无二进制时返回 ``[]`` 而不是抛错。
    """
    command = (
        tesseract_cmd
        or os.environ.get("OMNI_TESSERACT_CMD")
        or shutil.which("tesseract")
    )

    def _ocr(image: Any) -> list[dict[str, Any]]:
        try:
            import pytesseract
        except Exception as exc:  # noqa: BLE001 - 环境未装 pytesseract
            logger.warning("pytesseract 不可用，跳过 OCR：%s", exc)
            return []

        if command:
            pytesseract.pytesseract.tesseract_cmd = command

        try:
            data = pytesseract.image_to_data(
                _coerce_pil_image(image),
                lang=lang,
                config=f"--dpi {int(dpi)}",
                output_type=pytesseract.Output.DICT,
            )
        except Exception as exc:  # noqa: BLE001 - 二进制缺失/识别失败都降级为空
            logger.warning(
                "Tesseract OCR 失败（lang=%s, cmd=%s）：%s", lang, command or "PATH", exc
            )
            return []

        groups: dict[tuple[int, int, int], dict[str, Any]] = {}
        words = data.get("text") or []
        confs = data.get("conf") or []
        for index, raw_text in enumerate(words):
            text = str(raw_text or "").strip()
            if not text:
                continue
            try:
                conf = float(confs[index]) if index < len(confs) else 0.0
            except (TypeError, ValueError):
                conf = 0.0
            if conf < 0:
                continue

            def _num(key: str, fallback: int = 0) -> int:
                values = data.get(key) or []
                if index >= len(values):
                    return fallback
                try:
                    return int(values[index])
                except (TypeError, ValueError):
                    return fallback

            group_key = (_num("block_num"), _num("par_num"), _num("line_num"))
            group = groups.setdefault(
                group_key, {"text": "", "bbox": None, "conf_sum": 0.0, "count": 0}
            )
            group["text"] = _join_words(group["text"], text)
            group["conf_sum"] += conf
            group["count"] += 1
            word_bbox = (_num("left"), _num("top"), _num("width"), _num("height"))
            left, top, width, height = word_bbox
            right, bottom = left + width, top + height
            if group["bbox"] is None:
                group["bbox"] = [left, top, right, bottom]
            else:
                box = group["bbox"]
                box[0] = min(box[0], left)
                box[1] = min(box[1], top)
                box[2] = max(box[2], right)
                box[3] = max(box[3], bottom)

        blocks: list[dict[str, Any]] = []
        for group_key in sorted(groups):
            group = groups[group_key]
            bbox = group["bbox"]
            if not bbox:
                continue
            count = max(1, int(group["count"]))
            blocks.append(
                {
                    "text": group["text"],
                    "bbox": tuple(float(v) for v in bbox),
                    "conf": float(group["conf_sum"]) / count,
                    "size": float(max(1.0, bbox[3] - bbox[1])),
                }
            )
        return blocks

    return _ocr
