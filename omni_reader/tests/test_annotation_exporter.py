"""T04 标注功能单测 — 导出器（annotation_exporter）

覆盖点（来自任务要求第 4 项）：
- ``build_markdown``：含页码/类型/笔记；``selected_text`` 为空时不输出引用块；
- ``build_json``：返回 9 个字段 + float rect；
- ``sanitize_filename``：剥离非法字符、去尾点/空格、截断、全非法时兜底；
- ``export_markdown``/``export_json``：写入临时 ``dest_dir``，文件名 ``{标题}_标注.md/.json``，
  内容正确，覆盖写入无 ``.tmp`` 残留。

导出器仅在未传 ``dest_dir`` 时才触碰 Qt（QStandardPaths），故本文件传入显式
``dest_dir``，完全不依赖 Qt；但模块顶部 import PyQt6，需先设离屏平台。
"""

import json
import os
import sys
from pathlib import Path

# 必须在 import PyQt6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from src.core.book_manager import Annotation, Book  # noqa: E402
from src.core.annotation_exporter import (  # noqa: E402
    build_markdown,
    build_json,
    export_markdown,
    export_json,
    sanitize_filename,
    _MAX_TITLE_LEN,
)


def _book(title="测试书", book_id="book1"):
    return Book(
        book_id=book_id,
        file_path="dummy.pdf",
        file_hash="h",
        format="pdf",
        title=title,
        author="作者甲",
        page_count=10,
        metadata={},
    )


def _ann(**kw):
    base = dict(
        annotation_id="a1",
        book_id="book1",
        annotation_type="highlight",
        page=0,
        rect=(0.1, 0.2, 0.3, 0.4),
        selected_text="",
        highlight_color="yellow",
        comment="",
        created_at="2026-01-01T00:00:00+00:00",
    )
    base.update(kw)
    return Annotation(**base)


# ============================================================
# 1. build_markdown
# ============================================================
class TestBuildMarkdown:
    def test_includes_page_type_and_comment(self):
        book = _book()
        ann = _ann(
            annotation_type="highlight", page=0,
            comment="我的笔记", selected_text="",
        )
        md = build_markdown(book, [ann])
        # 1-indexed 页码
        assert "第 1 页" in md
        # 类型中文标签
        assert "高亮" in md
        # 笔记
        assert "我的笔记" in md
        # 标题含书名
        assert "测试书" in md

    def test_omits_reference_block_when_selected_text_empty(self):
        """selected_text 为空时不应输出引用块（``> `` 行）。"""
        book = _book()
        ann = _ann(comment="只有笔记", selected_text="")
        md = build_markdown(book, [ann])
        assert "\n> " not in md

    def test_includes_reference_block_when_selected_text_present(self):
        book = _book()
        ann = _ann(selected_text="划重点的句子", comment="笔记内容")
        md = build_markdown(book, [ann])
        assert "> 划重点的句子" in md
        assert "笔记内容" in md

    def test_multiple_annotations_sorted_by_page(self):
        book = _book()
        a_lo = _ann(annotation_id="lo", page=2, comment="后")
        a_hi = _ann(annotation_id="hi", page=0, comment="先")
        md = build_markdown(book, [a_lo, a_hi])
        # 按页码升序：先出现“先”（第1页），后出现“后”（第3页）
        assert md.index("先") < md.index("后")

    def test_empty_annotation_list(self):
        md = build_markdown(_book(), [])
        assert "暂无标注" in md


# ============================================================
# 2. build_json
# ============================================================
class TestBuildJson:
    def test_returns_nine_fields_and_float_rect(self):
        book = _book()
        ann = _ann(
            annotation_id="a1", book_id="book1",
            annotation_type="underline", page=2,
            rect=(0.1, 0.2, 0.3, 0.4),
            selected_text="x", highlight_color="green", comment="c",
        )
        data = build_json(book, [ann])
        assert data["annotation_count"] == 1
        d = data["annotations"][0]
        assert set(d.keys()) == {
            "annotation_id", "book_id", "annotation_type", "page",
            "rect", "selected_text", "highlight_color", "comment",
            "created_at",
        }
        # rect 必须是 float 列表
        assert d["rect"] == [0.1, 0.2, 0.3, 0.4]
        assert all(isinstance(v, float) for v in d["rect"])
        assert d["page"] == 2
        assert d["annotation_type"] == "underline"

    def test_empty_list(self):
        data = build_json(_book(), [])
        assert data["annotation_count"] == 0
        assert data["annotations"] == []
        assert data["book"]["title"] == "测试书"


# ============================================================
# 3. sanitize_filename
# ============================================================
class TestSanitizeFilename:
    def test_strips_illegal_chars(self):
        # \ / : * ? " < > | 以及控制字符 -> _
        assert sanitize_filename('a/b:c*?') == "a_b_c__"
        assert sanitize_filename('a<b>c') == "a_b_c"

    def test_control_chars_replaced(self):
        assert sanitize_filename("a\x01b") == "a_b"

    def test_empty_falls_back(self):
        assert sanitize_filename("") == "未命名书籍"
        assert sanitize_filename("   ") == "未命名书籍"

    def test_all_illegal_falls_back(self):
        # 全是非法字符，清洗后仅剩 _ ，strip("_ ") 变空 -> 兜底
        assert sanitize_filename("///") == "未命名书籍"
        assert sanitize_filename('<>"|') == "未命名书籍"

    def test_trailing_dot_and_space_stripped(self):
        assert sanitize_filename("book.") == "book"
        assert sanitize_filename("book ") == "book"
        assert sanitize_filename("book. ") == "book"

    def test_truncation_to_max_len(self):
        out = sanitize_filename("x" * 200)
        assert len(out) == _MAX_TITLE_LEN

    def test_normal_title_unchanged(self):
        assert sanitize_filename("Normal Title 123") == "Normal Title 123"


# ============================================================
# 4. export_markdown / export_json 落盘
# ============================================================
class TestExportFiles:
    def test_export_markdown_writes_expected_file(self, tmp_path):
        book = _book("我的书")
        anns = [_ann(page=0, comment="笔记一", selected_text="文本一")]
        dest = export_markdown(book, anns, dest_dir=tmp_path)
        # 文件名：sanitize(标题)_标注.md
        assert dest.name == "我的书_标注.md"
        assert dest.exists()
        # 内容应与 build_markdown 一致
        assert dest.read_text(encoding="utf-8") == build_markdown(book, anns)
        # 原子写入后无 .tmp 残留
        assert not list(tmp_path.glob("*.tmp"))

    def test_export_json_writes_expected_file(self, tmp_path):
        book = _book("JsonBook")
        anns = [_ann(page=3, rect=(0.1, 0.2, 0.3, 0.4))]
        dest = export_json(book, anns, dest_dir=tmp_path)
        assert dest.name == "JsonBook_标注.json"
        assert dest.exists()
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        assert loaded["annotation_count"] == 1
        assert loaded["annotations"][0]["rect"] == [0.1, 0.2, 0.3, 0.4]
        assert not list(tmp_path.glob("*.tmp"))

    def test_export_filename_uses_sanitized_title(self, tmp_path):
        book = _book("a/b:c*?")
        dest = export_markdown(book, [], dest_dir=tmp_path)
        # sanitize("a/b:c*?") == "a_b_c__"
        assert dest.name == "a_b_c___标注.md"

    def test_overwrite_writes_cleanly_no_tmp_leftover(self, tmp_path):
        book = _book("覆盖书")
        anns1 = [_ann(page=0, comment="v1")]
        anns2 = [_ann(page=5, comment="v2")]
        p1 = export_markdown(book, anns1, dest_dir=tmp_path)
        p2 = export_markdown(book, anns2, dest_dir=tmp_path)
        # 同书名 -> 同路径
        assert p1 == p2
        # 覆盖后内容应为最新版本
        assert p2.read_text(encoding="utf-8") == build_markdown(book, anns2)
        # 两次写均无 .tmp 残留
        assert not list(tmp_path.glob("*.tmp"))
