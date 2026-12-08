"""微信消息格式化：安全 markdown 子集、分区、分片、禁表格。"""

from __future__ import annotations

from luckycat.weixin_format import (
    DEFAULT_CHUNK_CHARS,
    bold,
    empty_placeholder,
    format_section,
    format_weixin_message,
    sanitize_weixin_markdown,
    split_weixin_message,
)


def test_chunk_limit_is_near_ilink_safe_cap() -> None:
    # 过往 700 过紧；社区可靠约 1800–2000，观测成功可达 ~2374
    assert DEFAULT_CHUNK_CHARS >= 1800
    assert DEFAULT_CHUNK_CHARS <= 2400


def test_sanitize_replaces_angle_brackets() -> None:
    assert "<tag>" not in sanitize_weixin_markdown("a<tag>b")
    assert "＜tag＞" in sanitize_weixin_markdown("a<tag>b")


def test_bold_and_empty() -> None:
    assert bold("你好") == "**你好**"
    assert empty_placeholder() == "无"


def test_format_section_empty_is_wu() -> None:
    text = format_section({"key": "add", "title": "该买/可加仓", "items": []})
    assert "【该买/可加仓】" in text
    assert "无" in text


def test_format_section_no_markdown_table() -> None:
    body = format_section({"key": "conclusion", "title": "今日结论一句话", "body": "今天偏谨慎。"})
    assert "今天偏谨慎。" in body

    # 即使传入 kind=table，也必须降级为列表，禁止 | 表
    table = format_section(
        {
            "key": "compare",
            "title": "昨收 vs 今开 对比",
            "kind": "table",
            "headers": ["标的", "昨收", "今开/盘前", "变化"],
            "rows": [["海光信息(688041.SH)", "193", "195.94", "+1.52%"]],
        }
    )
    assert "|" not in table
    assert "•" in table
    assert "海光信息 昨收 193 → 今开 195.94（+1.52%）" in table


def test_compare_list_items() -> None:
    text = format_weixin_message(
        title="盘前复盘",
        sections=[
            {
                "key": "compare",
                "title": "昨收 vs 今开 对比",
                "items": ["海光信息 昨收 193 → 今开 195.94（+1.52%）"],
            }
        ],
    )
    assert "|" not in text
    assert "• 海光信息 昨收 193 → 今开 195.94（+1.52%）" in text


def test_format_message_sections_and_split_markers() -> None:
    sections = [
        {"key": "conclusion", "title": "今日结论一句话", "body": "先别急着加仓。"},
        {"key": "add", "title": "该买/可加仓", "items": []},
        {
            "key": "sell",
            "title": "该卖/减仓",
            "items": [{"name": "测试", "code": "000001.SZ", "action": "减仓", "reason": "昨收「卖出」"}],
        },
    ]
    text = format_weixin_message(
        title="盘前复盘 2026-12-08", sections=sections, footer="上一交易日：2026-12-05"
    )
    assert text.startswith("# 盘前复盘")
    assert "---" in text
    assert "【该买/可加仓】" in text
    assert "无" in text
    assert "|" not in text

    # 短文不拆
    assert split_weixin_message(text) == [text.strip()]

    # 超限才拆，并带 1/2
    long_sections = []
    for i in range(8):
        long_sections.append(
            {
                "key": f"s{i}",
                "title": f"分区{i}",
                "items": [f"条目{i}-{j}：" + ("内容" * 40) for j in range(3)],
            }
        )
    long = format_weixin_message(title="长消息", sections=long_sections)
    parts = split_weixin_message(long, max_chars=500)
    assert len(parts) >= 2
    assert parts[0].startswith("（1/")
    assert "）" in parts[0][:8]
    assert all(len(p) <= 500 + 10 for p in parts)  # 含「(n/m)」前缀余量
