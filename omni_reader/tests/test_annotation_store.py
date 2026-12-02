"""T04 标注功能单测 — 数据模型 + 存储（annotation_store）

覆盖点（来自任务要求第 1 项）：
1. ``Annotation`` 构造只需 ``rect``，不再需要 ``start_pos``/``end_pos``；
2. ``save_annotation`` -> ``load_annotations`` 完整 round-trip（含 rect 与所有字段）；
3. ``update_annotation`` 修改 comment/highlight_color/annotation_type/page 并持久化；
4. ``delete_annotation`` 删除生效；
5. 旧数据 / 缺失 ``rect`` 时加载默认 ``(0,0,0,0)``。

本文件不依赖 PyQt（存储层与 Qt 解耦），运行更快、更聚焦。
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from src.core.book_manager import Annotation  # noqa: E402
from src.core.annotation_store import (  # noqa: E402
    load_annotations,
    save_annotation,
    update_annotation,
    delete_annotation,
)


# ============================================================
# 存储目录重定向 fixture
# ============================================================
@pytest.fixture
def books_tmp(tmp_path, monkeypatch):
    """把书籍存储目录重定向到临时目录，避免触碰真实 userdata/（且 userdata 被 gitignore）。

    ``get_books_dir()`` 读取 ``src.utils.path_utils.BOOKS_DIR`` 模块全局，
    故 monkeypatch 该属性即可让 annotation_store 读写落在临时目录。
    """
    monkeypatch.setattr("src.utils.path_utils.BOOKS_DIR", tmp_path)
    monkeypatch.setattr("src.constants.BOOKS_DIR", tmp_path)
    return tmp_path


# ============================================================
# 1. 数据模型
# ============================================================
class TestAnnotationDataModel:
    """验证 Annotation 数据模型：rect 是主几何字段，无 start_pos/end_pos。"""

    def test_constructs_with_rect_only(self):
        ann = Annotation(
            annotation_id="a1",
            book_id="b1",
            annotation_type="underline",
            page=0,
            rect=(0.1, 0.2, 0.3, 0.4),
        )
        assert ann.rect == (0.1, 0.2, 0.3, 0.4)
        # 设计 §3.1：几何统一用 rect，旧 start_pos/end_pos 已移除
        assert not hasattr(ann, "start_pos")
        assert not hasattr(ann, "end_pos")
        # 类型受限为 underline / highlight
        assert ann.annotation_type in {"underline", "highlight"}

    def test_rect_has_sensible_default(self):
        ann = Annotation(
            annotation_id="a1", book_id="b1",
            annotation_type="highlight", page=0,
        )
        assert ann.rect == (0.0, 0.0, 0.0, 0.0)


# ============================================================
# 2. save / load round-trip
# ============================================================
class TestAnnotationStoreRoundTrip:
    """save_annotation 与 load_annotations 的往返一致性。"""

    def test_save_then_load_roundtrip_rect_and_fields(self, books_tmp):
        ann = Annotation(
            annotation_id="a1",
            book_id="b2",
            annotation_type="underline",
            page=2,
            rect=(0.1, 0.2, 0.3, 0.4),
            selected_text="选中文本",
            highlight_color="green",
            comment="我的笔记",
            created_at="2026-01-01T00:00:00+00:00",
        )
        save_annotation(ann)
        loaded = load_annotations("b2")
        assert len(loaded) == 1
        got = loaded[0]
        assert got.annotation_id == "a1"
        # rect 经 JSON 往返后容器变为 list（JSON 无 tuple 类型），但四个 float 值必须原样保留
        assert tuple(got.rect) == (0.1, 0.2, 0.3, 0.4)
        assert got.rect[0] == 0.1 and got.rect[3] == 0.4
        assert got.annotation_type == "underline"
        assert got.page == 2
        assert got.selected_text == "选中文本"
        assert got.highlight_color == "green"
        assert got.comment == "我的笔记"
        assert got.created_at == "2026-01-01T00:00:00+00:00"

    def test_save_multiple_annotations_accumulate(self, books_tmp):
        for i in range(3):
            save_annotation(Annotation(
                annotation_id=f"id{i}",
                book_id="b5",
                annotation_type="highlight",
                page=i,
                rect=(0.0, 0.0, 1.0, 1.0),
            ))
        anns = load_annotations("b5")
        assert len(anns) == 3
        assert {a.page for a in anns} == {0, 1, 2}

    def test_load_missing_book_returns_empty(self, books_tmp):
        # userdata 不存在该书时返回空列表（不抛异常）
        assert load_annotations("nonexistent") == []


# ============================================================
# 3. update
# ============================================================
class TestAnnotationUpdate:
    """update_annotation 修改多个字段并持久化（跨 reload 仍生效）。"""

    def test_update_all_fields_and_persist(self, books_tmp):
        ann = Annotation(
            annotation_id="a1", book_id="b3",
            annotation_type="underline", page=0,
            rect=(0.0, 0.0, 1.0, 1.0),
        )
        save_annotation(ann)
        update_annotation(
            "a1", "b3",
            comment="new comment",
            highlight_color="blue",
            annotation_type="highlight",
            page=7,
        )
        # 立即读取
        loaded = load_annotations("b3")
        assert len(loaded) == 1
        assert loaded[0].comment == "new comment"
        assert loaded[0].highlight_color == "blue"
        assert loaded[0].annotation_type == "highlight"
        assert loaded[0].page == 7
        # 跨 reload 仍生效（验证真正写入磁盘而非仅内存）
        reloaded = load_annotations("b3")
        assert reloaded[0].page == 7
        assert reloaded[0].annotation_type == "highlight"

    def test_update_is_idempotent_for_same_values(self, books_tmp):
        save_annotation(Annotation(
            annotation_id="a1", book_id="b3",
            annotation_type="highlight", page=1,
            rect=(0.2, 0.2, 0.8, 0.8), comment="c",
        ))
        update_annotation("a1", "b3", comment="c")
        loaded = load_annotations("b3")
        assert loaded[0].comment == "c"
        assert loaded[0].page == 1


# ============================================================
# 4. delete
# ============================================================
class TestAnnotationDelete:
    def test_delete_removes_annotation(self, books_tmp):
        save_annotation(Annotation(
            annotation_id="a1", book_id="b4",
            annotation_type="highlight", page=0,
            rect=(0.0, 0.0, 1.0, 1.0),
        ))
        assert len(load_annotations("b4")) == 1
        delete_annotation("a1", "b4")
        assert load_annotations("b4") == []

    def test_delete_only_target(self, books_tmp):
        save_annotation(Annotation(
            annotation_id="a1", book_id="b4",
            annotation_type="highlight", page=0, rect=(0, 0, 1, 1),
        ))
        save_annotation(Annotation(
            annotation_id="a2", book_id="b4",
            annotation_type="underline", page=1, rect=(0, 0, 1, 1),
        ))
        delete_annotation("a1", "b4")
        remaining = load_annotations("b4")
        assert len(remaining) == 1
        assert remaining[0].annotation_id == "a2"


# ============================================================
# 5. 旧数据 / 缺失 rect 默认 (0,0,0,0)
# ============================================================
class TestAnnotationLegacyRectDefault:
    def test_missing_rect_defaults_to_zero_tuple(self, books_tmp):
        """模拟旧版数据（无 rect 字段）落盘，加载时应回退为 (0,0,0,0)。"""
        raw = {
            "book": {},
            "progress": None,
            "bookmarks": [],
            "annotations": [
                {
                    "annotation_id": "x1",
                    "book_id": "b1",
                    "annotation_type": "highlight",
                    "page": 3,
                }
            ],
        }
        (books_tmp / "b1.json").write_text(
            json.dumps(raw), encoding="utf-8"
        )
        anns = load_annotations("b1")
        assert len(anns) == 1
        assert anns[0].rect == (0.0, 0.0, 0.0, 0.0)
        assert anns[0].page == 3
        assert anns[0].annotation_type == "highlight"
