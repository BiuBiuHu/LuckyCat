"""文件栏只列出分析产物，不列出消息流水和运行过程。"""

from luckycat.chat_runner import list_conversation_files, list_conversations_tree


def test_file_list_keeps_reports_and_hides_process(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    monkeypatch.setattr("luckycat.paths.REPO_ROOT", tmp_path)
    monkeypatch.setattr("luckycat.paths.INTERNAL", tmp_path / "internal")
    cid = "conv-art"
    d = tmp_path / "internal" / "conversations" / cid
    d.mkdir(parents=True)
    (d / "messages.ndjson").write_text('{"role":"user","content":"看看持仓"}\n', encoding="utf-8")
    (d / "latest_summary.json").write_text("{}", encoding="utf-8")
    (d / "meta.json").write_text("{}", encoding="utf-8")
    (d / "portfolio-20261203.md").write_text("# 持仓复盘\n", encoding="utf-8")
    (d / "portfolio-board.md").write_text("# 看板\n", encoding="utf-8")
    (d / "shot.png").write_bytes(b"png")

    names = {row["name"] for row in list_conversation_files(cid)}
    assert names == {"portfolio-20261203.md", "portfolio-board.md", "shot.png"}

    tree = list_conversations_tree()
    assert len(tree) == 1
    assert tree[0]["runs"] == []
    assert {row["name"] for row in tree[0]["files"]} == names
