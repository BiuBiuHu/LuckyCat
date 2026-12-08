"""微信消息格式化：安全 markdown 子集、分区、分片。"""

from __future__ import annotations

from luckycat.weixin_format import (
    bold,
    empty_placeholder,
    format_section,
    format_weixin_message,
    sanitize_weixin_markdown,
    split_weixin_message,
)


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


def test_format_section_table_and_body() -> None:
    body = format_section({"key": "conclusion", "title": "今日结论一句话", "body": "今天偏谨慎。"})
    assert "今天偏谨慎。" in body
    assert "-" not in body.split("\n", 2)[-1]

    table = format_section(
        {
            "key": "compare",
            "title": "昨收 vs 今开 对比",
            "kind": "table",
            "headers": ["标的", "昨收", "今开/盘前", "变化"],
            "rows": [["茅台(600519.SH)", "1700", "1710", "+0.59%"]],
        }
    )
    assert "| 标的 |" in table
    assert "茅台" in table


def test_format_message_sections_and_split() -> None:
    sections = [
        {"key": "conclusion", "title": "今日结论一句话", "body": "先别急着加仓。"},
        {"key": "add", "title": "该买/可加仓", "items": []},
        {
            "key": "sell",
            "title": "该卖/减仓",
            "items": [{"name": "测试", "code": "000001.SZ", "action": "该卖/减仓", "reason": "昨收提示「卖出」"}],
        },
    ]
    text = format_weixin_message(title="盘前复盘 2026-12-08", sections=sections, footer="上一交易日：2026-12-05")
    assert text.startswith("# 盘前复盘")
    assert "---" in text
    assert "【该买/可加仓】" in text
    assert "无" in text
    assert "000001.SZ" in text

    long = text + ("\n\n" + ("段落内容" * 80)) * 6
    parts = split_weixin_message(long, max_chars=400)
    assert len(parts) >= 2
    assert all(len(p) <= 400 or p.count("\n") == 0 for p in parts)
