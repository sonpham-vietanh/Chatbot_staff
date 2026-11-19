"""Chế độ đồng hành cảm xúc: nhận diện tin nhắn, lời nhắc riêng, tìm tài liệu ưu tiên đoạn trích sách, gợi ý bên dưới."""
from app.rag.prompt_builder import MISSING_DOC_MARKER, build_prompt
from app.rag.suggestions import suggest_followups
from app.rag.support_mode import EXCERPT_PREFIX, SUPPORT_SUGGESTIONS, is_severe, is_support_message


def _hit(id_, title, score):
    return {"id": id_, "text": "nội dung", "score": score,
            "metadata": {"title": title, "source_file": title, "heading": "h", "version": "v0.1", "department": "Unassigned"}}


def test_detects_emotional_messages():
    for text in ("tôi bị căng thẳng", "Mình kiệt sức quá", "dạo này mất ngủ hoài", "tôi đang bị học sinh bắt nạt thì phải làm sao",
                 "Mình muốn kể thêm chuyện vừa xảy ra"):
        assert is_support_message(text), text


def test_policy_questions_stay_normal():
    for text in ("Nghỉ phép năm được mấy ngày?", "Thưởng Tết tối thiểu là bao nhiêu?", "Quy trình nghỉ việc gồm những bước nào?",
                 "Lương được trả vào ngày mấy?", "Hệ thống chấm công không ổn định"):
        assert not is_support_message(text), text


def test_short_follow_up_continues_support_but_hr_question_exits():
    history = [{"role": "user", "content": "tôi bị căng thẳng"}, {"role": "assistant", "content": "Mình nghe đây."}]
    assert is_support_message("học sinh chửi tôi trước lớp", history)
    assert is_support_message("ừ", history)
    assert not is_support_message("nghỉ phép năm được mấy ngày", history)
    long_question = " ".join(["từ"] * 60)
    assert not is_support_message(long_question, history)
    assert not is_support_message("lớp 3A hôm nay đi học muộn", [{"role": "user", "content": "xin chào"}])


def test_severe_detection():
    assert is_severe("tôi không muốn sống nữa")
    assert not is_severe("tôi bị căng thẳng")


def test_support_prompt_replaces_lookup_rules():
    contexts = [_hit("1:0", "Giáo viên căng thẳng", 0.6)]
    support = build_prompt("tôi bị căng thẳng", contexts, None, "- Quản lý trực tiếp: Nguyễn Văn A")
    assert "đồng hành tinh thần" in support and "115" in support and "096 306 1414" in support
    assert MISSING_DOC_MARKER in support
    assert "QUY TẮC BỔ SUNG" not in support
    normal = build_prompt("nghỉ phép năm được mấy ngày", contexts, None, None)
    assert "QUY TẮC BỔ SUNG" in normal and "đồng hành tinh thần" not in normal


def test_support_suggestions_replace_hr_defaults():
    chips = suggest_followups("tôi bị căng thẳng", "Mình nghe bạn.")
    assert chips and all(chip in SUPPORT_SUGGESTIONS for chip in chips)
    assert not any("Nghỉ phép" in chip or "Thưởng" in chip for chip in chips)
    assert any("nghỉ phép" in chip.lower() for chip in suggest_followups("nghỉ phép năm được mấy ngày", "12 ngày"))


class _Store:
    def __init__(self, hits):
        self.hits = hits
        self.queries = []

    def search(self, query, top_k, filters=None):
        self.queries.append(query)
        return list(self.hits)


def _pipeline(hits):
    from types import SimpleNamespace
    from app.rag.pipeline import AdvancedRAGPipeline
    rag = AdvancedRAGPipeline.__new__(AdvancedRAGPipeline)
    rag.settings = SimpleNamespace(top_k=10, min_relevance_score=0.22)
    rag.vector_store = _Store(hits)
    rag.lexical = False
    rag.llm = SimpleNamespace(complete=lambda *a, **k: "")
    return rag


def test_retrieval_hides_excerpts_for_policy_and_includes_them_in_support_mode():
    hits = [_hit("1:0", "Quy định nghỉ phép", 0.7), _hit("2:0", f"{EXCERPT_PREFIX} — The Well-Balanced Teacher, Chương 2", 0.55),
            _hit("3:0", "Giáo viên quá tải", 0.6), _hit("4:0", "Tổng quan Học thuật & Chương trình", 0.95),
            _hit("5:0", "ASCD — Người Giáo Viên Cân Bằng", 0.9)]
    rag = _pipeline(hits)
    normal = [item["id"] for item in rag.retrieve("nghỉ phép năm", None)]
    assert "2:0" not in normal and {"1:0", "3:0"} <= set(normal)
    support = [item["id"] for item in rag.retrieve("tôi bị căng thẳng", None)]
    assert "2:0" in support                       # đoạn trích sách có mặt (được cộng điểm nhẹ)
    assert "4:0" not in support and "5:0" not in support  # trang tổng quan / tóm tắt nguồn bị bỏ
    assert len(rag.vector_store.queries) == 3     # 1 lần cho câu thường, 2 lần (gốc + từ khoá sức khoẻ tinh thần) cho chế độ đồng hành


def test_support_mode_limits_excerpts():
    hits = [_hit(f"e{i}:0", f"{EXCERPT_PREFIX} — sách, mục {i}", 0.8 - i * 0.01) for i in range(8)] + [_hit("c:0", "Giáo viên quá tải", 0.5)]
    support = _pipeline(hits).retrieve("tôi bị căng thẳng", None)
    assert sum(1 for item in support if item["metadata"]["title"].startswith(EXCERPT_PREFIX)) == 4
    assert any(item["id"] == "c:0" for item in support)


def test_support_context_is_trimmed():
    hits = [_hit(f"{i}:0", f"Trang {i}", 0.9 - i * 0.01) for i in range(15)]
    rag = _pipeline(hits)
    _history, _results, seeds = rag._llm_inputs("tôi bị căng thẳng", None)
    assert len(seeds) == 8
    _history, _results, seeds = rag._llm_inputs("nghỉ phép năm", None)
    assert len(seeds) == 15  # câu thường không bị cắt thêm


def test_support_messages_are_not_stored_in_chat_logs_or_hr_notes():
    from app.api.routes import _log_chat
    from app.rag.support_mode import SUPPORT_LOG_PLACEHOLDER

    class Db:
        rows = []

        def insert(self, table, rows, returning=True):
            self.rows.append((table, rows))

    db = Db()
    _log_chat(db, "tôi bị căng thẳng vì học sinh bắt nạt", {"answer": "Mình nghe bạn.", "grounded": False, "citations": []}, None)
    assert db.rows[-1][1][0]["question"] == SUPPORT_LOG_PLACEHOLDER and db.rows[-1][1][0]["answer"] == SUPPORT_LOG_PLACEHOLDER
    _log_chat(db, "Nghỉ phép năm được mấy ngày?", {"answer": "12 ngày", "grounded": True, "citations": []}, None)
    assert db.rows[-1][1][0]["question"] == "Nghỉ phép năm được mấy ngày?"

    rag = _pipeline([])
    recorded = []
    rag._spawn = lambda target, *args: recorded.append(args)
    rag._worth_recording = lambda question: True
    from app.rag.prompt_builder import FALLBACK_ANSWER
    rag._finish_answer("quy định làm thêm giờ ngày lễ thế nào", [], None, [], [], FALLBACK_ANSWER)
    assert len(recorded) == 1                       # câu hỏi quy định không có tài liệu: vẫn báo HR như cũ
    rag._finish_answer("tôi bị căng thẳng", [], None, [], [], FALLBACK_ANSWER)
    assert len(recorded) == 1                       # lời tâm sự: không tạo phiếu


def test_company_questions_prefer_hr_pages():
    from app.rag.support_mode import is_company_question
    assert is_company_question("Quên chấm công thì bị tính thế nào?") and not is_company_question("tôi bị căng thẳng")
    hr = _hit("1:0", "Quy định thời gian làm việc", 0.5)
    hr["metadata"]["department"] = "HR"
    hits = [_hit("2:0", "PQA nhà trẻ chấm điểm", 0.6), hr]
    assert [i["id"] for i in _pipeline(hits).retrieve("Quên chấm công thì bị tính thế nào?", None)] == ["1:0", "2:0"]
    assert [i["id"] for i in _pipeline(hits).retrieve("Chấm điểm lớp học thế nào?", None)] == ["2:0", "1:0"]


def test_support_answers_hide_sources_but_policy_answers_keep_them():
    rag = _pipeline([])
    rag._worth_recording = lambda question: False
    hit = _hit("1:0", "Giáo viên quá tải", 0.6)
    raw = "Mình nghe bạn.\n[Nguồn: Giáo viên quá tải > h > v0.1]"
    support = rag._finish_answer("tôi bị căng thẳng", [], None, [hit], [hit], raw)
    assert support["citations"] == [] and "Nguồn" not in support["answer"]
    policy = rag._finish_answer("nghỉ phép năm được mấy ngày", [], None, [hit], [hit], "12 ngày/năm.\n[Nguồn: Giáo viên quá tải > h > v0.1]")
    assert policy["citations"]
