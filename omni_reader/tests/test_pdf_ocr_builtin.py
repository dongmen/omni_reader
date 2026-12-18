"""内置 Tesseract OCR 运行时集成测试。

覆盖：default_tesseract_cmd 开发/打包定位、create_tesseract_ocr 无参自动挂载、
显式 cmd/环境变量优先级、tessdata 注入与环境变量恢复、真实中文 OCR（有内置
引擎时）、无引擎降级。
"""

import os
import sys
import types
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.core import pdf_ocr as ocr_mod  # noqa: E402
from src.core.pdf_ocr import create_tesseract_ocr, default_tesseract_cmd  # noqa: E402


class _FakeOutput:
    DICT = "dict"


def _fake_pytesseract(calls: list[dict]):
    """构造最小 pytesseract 替身，记录每次调用的 cmd/config/环境变量。"""
    module = types.ModuleType("pytesseract")
    sub = types.SimpleNamespace(tesseract_cmd=None)
    module.pytesseract = sub
    module.Output = _FakeOutput

    def image_to_data(image, lang=None, config=None, output_type=None):
        calls.append(
            {
                "cmd": sub.tesseract_cmd,
                "lang": lang,
                "config": config,
                "tessdata_prefix": os.environ.get("TESSDATA_PREFIX"),
            }
        )
        return {
            "text": ["hello", "world"],
            "conf": ["95", "90"],
            "block_num": [1, 1],
            "par_num": [1, 1],
            "line_num": [1, 1],
            "left": [0, 50],
            "top": [0, 0],
            "width": [40, 40],
            "height": [20, 20],
        }

    module.image_to_data = image_to_data
    return module


def _install_fake(monkeypatch, calls):
    fake = _fake_pytesseract(calls)
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    return fake


# ============================================================
# 1. 开发模式定位
# ============================================================
def test_default_tesseract_cmd_dev_mode_returns_existing_paths():
    exe, tessdata = default_tesseract_cmd()
    assert exe is not None and tessdata is not None
    assert Path(exe).is_file(), exe
    assert Path(exe).name == "tesseract.exe"
    assert Path(tessdata).is_dir(), tessdata
    assert Path(tessdata, "chi_sim.traineddata").is_file()
    assert Path(exe).parent == Path(tessdata).parent


# ============================================================
# 2. 打包模式定位（mock sys.frozen / sys._MEIPASS）
# ============================================================
def test_default_tesseract_cmd_frozen_internal(monkeypatch, tmp_path):
    app = tmp_path / "OmniReader"
    exe_dir = app / "_internal"
    bundle = exe_dir / "tesseract"
    bundle.mkdir(parents=True)
    (bundle / "tesseract.exe").write_bytes(b"stub")
    (bundle / "tessdata").mkdir()

    fake_sys = types.SimpleNamespace(
        frozen=True,
        executable=str(app / "OmniReader.exe"),
        _MEIPASS=str(exe_dir),
    )
    monkeypatch.setattr(ocr_mod, "sys", fake_sys)

    exe, tessdata = default_tesseract_cmd()
    assert exe == str((bundle / "tesseract.exe").resolve())
    assert tessdata == str((bundle / "tessdata").resolve())


def test_default_tesseract_cmd_frozen_exe_dir_fallback(monkeypatch, tmp_path):
    """无 _MEIPASS 时也应尝试 exe 同级目录（PyInstaller 5.x / 老布局）。"""
    app = tmp_path / "OmniReader"
    bundle = app / "tesseract"
    bundle.mkdir(parents=True)
    (bundle / "tesseract.exe").write_bytes(b"stub")
    (bundle / "tessdata").mkdir()

    fake_sys = types.SimpleNamespace(
        frozen=True,
        executable=str(app / "OmniReader.exe"),
        _MEIPASS=None,
    )
    monkeypatch.setattr(ocr_mod, "sys", fake_sys)

    exe, tessdata = default_tesseract_cmd()
    assert exe == str((bundle / "tesseract.exe").resolve())
    assert Path(tessdata).is_dir()


def test_default_tesseract_cmd_frozen_not_found(monkeypatch, tmp_path):
    fake_sys = types.SimpleNamespace(
        frozen=True,
        executable=str(tmp_path / "OmniReader.exe"),
        _MEIPASS=str(tmp_path / "_internal"),
    )
    monkeypatch.setattr(ocr_mod, "sys", fake_sys)
    assert default_tesseract_cmd() == (None, None)


# ============================================================
# 3. 无参自动挂载 + tessdata 注入 + 环境变量恢复
# ============================================================
def test_create_ocr_no_cmd_uses_builtin_and_injects_tessdata(monkeypatch):
    exe, tessdata = default_tesseract_cmd()
    assert exe and tessdata  # 本仓库自带运行时

    calls: list[dict] = []
    _install_fake(monkeypatch, calls)
    monkeypatch.delenv("OMNI_TESSERACT_CMD", raising=False)
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)

    ocr = create_tesseract_ocr()
    blocks = ocr(Image.new("RGB", (100, 40), "white"))

    assert len(calls) == 1
    assert calls[0]["cmd"] == exe
    assert calls[0]["tessdata_prefix"] == tessdata
    # 保持原有 --dpi config，未塞入会被 Windows pytesseract 曲解的 --tessdata-dir。
    assert calls[0]["config"] == "--dpi 300"
    assert "TESSDATA_PREFIX" not in os.environ
    assert blocks and all(b["text"] for b in blocks)


def test_create_ocr_restores_preexisting_tessdata_prefix(monkeypatch):
    exe, tessdata = default_tesseract_cmd()
    assert exe and tessdata
    calls: list[dict] = []
    _install_fake(monkeypatch, calls)
    monkeypatch.delenv("OMNI_TESSERACT_CMD", raising=False)
    monkeypatch.setenv("TESSDATA_PREFIX", "sentinel")

    create_tesseract_ocr()(Image.new("RGB", (10, 10)))
    assert os.environ["TESSDATA_PREFIX"] == "sentinel"
    assert calls[0]["tessdata_prefix"] == tessdata


# ============================================================
# 4. 优先级：显式 cmd > 环境变量 > 内置
# ============================================================
def test_explicit_cmd_beats_builtin(monkeypatch):
    calls: list[dict] = []
    _install_fake(monkeypatch, calls)
    monkeypatch.delenv("OMNI_TESSERACT_CMD", raising=False)
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    monkeypatch.setattr(
        ocr_mod, "default_tesseract_cmd", lambda: ("BUILTIN_EXE", "BUILTIN_TESSDATA")
    )

    create_tesseract_ocr(tesseract_cmd="MY_OWN_TESSERACT")(
        Image.new("RGB", (10, 10))
    )
    assert calls[0]["cmd"] == "MY_OWN_TESSERACT"
    # 用户自带引擎时不应注入内置 tessdata。
    assert calls[0]["tessdata_prefix"] is None


def test_env_cmd_beats_builtin(monkeypatch):
    calls: list[dict] = []
    _install_fake(monkeypatch, calls)
    monkeypatch.setenv("OMNI_TESSERACT_CMD", "ENV_TESSERACT")
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    monkeypatch.setattr(
        ocr_mod, "default_tesseract_cmd", lambda: ("BUILTIN_EXE", "BUILTIN_TESSDATA")
    )

    create_tesseract_ocr()(Image.new("RGB", (10, 10)))
    assert calls[0]["cmd"] == "ENV_TESSERACT"
    assert calls[0]["tessdata_prefix"] is None


def test_no_engine_still_returns_callable(monkeypatch):
    """无引擎时保持降级语义：返回 callable，不抛异常。"""
    calls: list[dict] = []
    _install_fake(monkeypatch, calls)
    monkeypatch.delenv("OMNI_TESSERACT_CMD", raising=False)
    monkeypatch.setattr(ocr_mod, "default_tesseract_cmd", lambda: (None, None))
    monkeypatch.setattr(ocr_mod.shutil, "which", lambda name: None)

    ocr = create_tesseract_ocr()
    assert callable(ocr)
    ocr(Image.new("RGB", (10, 10)))
    assert calls[0]["cmd"] is None


# ============================================================
# 5. 真实中文 OCR（仅在内置引擎可用时）
# ============================================================
def test_real_chinese_ocr_with_builtin_engine():
    exe, _ = default_tesseract_cmd()
    if not exe or not Path(exe).is_file():
        pytest.skip("内置 Tesseract 不可用")

    font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
    if not font_path.is_file():
        pytest.skip("系统中文字体不可用")

    image = Image.new("RGB", (700, 120), "white")
    draw = ImageDraw.Draw(image)
    draw.text((10, 30), "OmniReader OCR 中文测试", fill="black",
              font=ImageFont.truetype(str(font_path), 40))

    ocr = create_tesseract_ocr()  # 不传参，走内置自动定位
    blocks = ocr(image)
    joined = "".join(str(b["text"]) for b in blocks).replace(" ", "")
    assert joined, "真实 OCR 未产出任何文本"
    assert "OmniReader" in joined
    assert "中文" in joined or "中 文" in joined
