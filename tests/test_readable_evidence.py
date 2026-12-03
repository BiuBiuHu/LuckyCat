"""证据被模型拆成逐字时，报告里应拼回一整句。"""

from luckycat.chat_runner import _symbol_report_md
from luckycat.nodes import readable_evidence


def test_string_evidence_is_one_item() -> None:
    text = "多头：现价383.5，日涨2.1"
    out = readable_evidence(text)
    assert out == [{"type": "INFERENCE", "text": text, "source": "llm:trader"}]


def test_character_shards_join_into_one_sentence() -> None:
    shards = [
        {"type": "INFERENCE", "text": ch, "source": "llm:trader"}
        for ch in "多头：现价383.5日涨2."
    ]
    out = readable_evidence(shards)
    assert len(out) == 1
    assert out[0]["text"] == "多头：现价383.5日涨2."
    assert out[0]["source"] == "llm:trader"


def test_real_sentences_stay_separate() -> None:
    out = readable_evidence(
        [
            {"type": "FACT", "text": "当日上涨 1.2%", "source": "quotes"},
            {"type": "INFERENCE", "text": "靠近成本，先持有", "source": "llm:trader"},
        ]
    )
    assert [item["text"] for item in out] == ["当日上涨 1.2%", "靠近成本，先持有"]


def test_symbol_report_shows_one_evidence_line() -> None:
    md = _symbol_report_md(
        query="看看茅台",
        code="600519.SH",
        card={
            "name": "贵州茅台",
            "action": "持有",
            "confidence": "低",
            "evidence": [{"type": "INFERENCE", "text": ch, "source": "llm:trader"} for ch in "现价稳住"],
        },
        summary={"gate": "红", "gate_note": ""},
        elapsed_s=1.2,
    )
    assert md.count("[INFERENCE]") == 1
    assert "现价稳住" in md
    assert "- [INFERENCE] 现 （llm:trader）" not in md
