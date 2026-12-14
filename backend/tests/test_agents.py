import httpx
import pytest

from app.agents.assessment import difficulty_counts, normalize_blueprint
from app.agents.schemas import Blueprint, BlueprintSlot, GenBatch
from app.llm.base import LLMError, Message, ProviderUnavailable
from app.llm.config import GeminiProviderConfig, ModelSpec, get_models_config
from app.llm.fake import FakeLLMClient
from app.llm.gemini import GeminiClient
from app.llm.router import LLMRouter, extract_json
from tests.conftest import create_course, register, run_jobs, upload
from tests.fake_llm import ScriptedLLM
from tests.pdfs import english_pdf, german_pdf


class _NullUsage:
    async def record(self, **kw):
        return None


# ----------------------------------------------------------------------------------- LLM layer
async def test_fallback_to_local_model_when_cloud_fails():
    calls = []

    class Failing(FakeLLMClient):
        async def complete(self, spec, messages, **kw):
            calls.append(spec.model)
            if spec.model == "fake-cloud":
                raise ProviderUnavailable("quota exhausted")
            return await super().complete(spec, messages, **kw)

    scripted = ScriptedLLM()
    router = LLMRouter(get_models_config(), {"fake": Failing(scripted)}, usage=_NullUsage())
    out = await router.structured("planner", [Message("user", "Plan exactly 2 items.\n  - short_answer: x")], Blueprint)
    assert len(out.slots) == 2
    assert calls == ["fake-cloud", "fake-local"]


async def test_json_repair_and_retry():
    scripted = ScriptedLLM()
    scripted.invalid_json_once.add("planner")
    router = LLMRouter(get_models_config(), {"fake": FakeLLMClient(scripted)}, usage=_NullUsage())
    out = await router.structured("planner", [Message("user", "Plan exactly 3 items.\n  - short_answer: x")], Blueprint)
    assert len(out.slots) == 3
    assert scripted.calls["planner"] == 2  # broken JSON -> repair turn -> valid


async def test_schema_validation_failure_raises_after_all_models():
    router = LLMRouter(get_models_config(), {"fake": FakeLLMClient(lambda a, m, s: {"wrong": 1})},
                       usage=_NullUsage(), repair_attempts=1)
    with pytest.raises(LLMError):
        await router.structured("generator", [Message("user", "x")], GenBatch)


def test_extract_json_variants():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('<think>hmm</think> Sure! {"a": {"b": "}"}} trailing') == {"a": {"b": "}"}}
    with pytest.raises(ValueError):
        extract_json('{"a": 1')


async def test_gemini_retries_on_429_then_succeeds(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-goog-api-key"))
        if len(seen) < 3:
            return httpx.Response(429, json={"error": {"details": [{"retryDelay": "0.01s"}]}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]},
                                                         "finishReason": "STOP"}],
                                         "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3}})

    client = GeminiClient(GeminiProviderConfig(backoff_base_s=0.01, max_retries=4), api_key="test-key")
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://x")  # noqa: SLF001
    resp = await client.complete(ModelSpec(provider="gemini", model="gemini-flash-latest"),
                                 [Message("system", "s"), Message("user", "u")], json_schema={"type": "object"})
    assert resp.text == '{"ok": true}' and resp.prompt_tokens == 5
    assert len(seen) == 3 and seen[0] == "test-key"


async def test_gemini_without_key_is_skipped_in_chain():
    from app.llm.config import ModelsConfig

    cfg = ModelsConfig.model_validate({
        "models": {"g": {"provider": "gemini", "model": "gemini-pro-latest"}, "q": {"provider": "fake", "model": "q"}},
        "agents": {"generator": {"model": "g", "fallback": "q"}}})
    router = LLMRouter(cfg, {"gemini": GeminiClient(GeminiProviderConfig(api_key_env="NOPE_NOT_SET")),
                             "fake": FakeLLMClient(lambda a, m, s: "hi")}, usage=_NullUsage())
    assert [s.provider for _, s in router.chain("generator")] == ["fake"]


# ----------------------------------------------------------------------------------- planning
def test_blueprint_normalisation_enforces_counts_and_points():
    counts = difficulty_counts(10, {"easy": 30, "medium": 50, "hard": 20})
    assert counts == {"easy": 3, "medium": 5, "hard": 2}
    bp = Blueprint(title="t", slots=[BlueprintSlot(slot=1, topic="A", search_query="a", item_type="essay",
                                                   difficulty="hard", bloom_level="analyze", points=3)] * 4)
    bp = normalize_blueprint(bp, 10, ["multiple_choice", "short_answer"], counts, 50, ["A", "B"])
    assert len(bp.slots) == 10 and [s.slot for s in bp.slots] == list(range(1, 11))
    assert {s.item_type for s in bp.slots} <= {"multiple_choice", "short_answer"}
    got = {d: sum(1 for s in bp.slots if s.difficulty == d) for d in ("easy", "medium", "hard")}
    assert got == counts
    assert sum(s.points for s in bp.slots) == 50


# ----------------------------------------------------------------------------------- full pipelines
async def _course_with_lectures(client):
    h = await register(client)
    course = await create_course(client, h, language="en")
    en = (await upload(client, h, course["id"], english_pdf(), "Optimization.pdf"))["lecture"]
    de = (await upload(client, h, course["id"], german_pdf(), "Neuronale Netze.pdf"))["lecture"]
    await run_jobs()
    return h, course, [en["id"], de["id"]]


async def _generate(client, h, course, lecture_ids, content_type, **opts):
    body = {"course_id": course["id"], "lecture_ids": lecture_ids, "content_type": content_type,
            "prompt": opts.pop("prompt", "Focus on optimisation."), "options": opts}
    r = await client.post("/api/generations", json=body, headers=h)
    assert r.status_code == 201, r.text
    gen = r.json()
    await run_jobs()
    detail = (await client.get(f"/api/generations/{gen['id']}", headers=h)).json()
    assert detail["status"] == "ready", (detail["error"], detail["job"])
    return detail


async def test_exam_pipeline_end_to_end(client, llm):
    llm.reject_once = {2}  # validator rejects item 2 once -> must be regenerated
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "exam", num_items=6, total_points=30,
                        item_types=["multiple_choice", "short_answer", "problem"])
    items = [i for i in d["items"] if i["version"] == "A"]
    assert len(items) == 6
    assert sum(i["points"] for i in items) == 30
    # every item cites lecture + page
    for it in items:
        assert it["citations"], it
        c = it["citations"][0]
        assert c["lecture_title"] in ("Optimization", "Neuronale Netze") and c["page_start"] >= 1
        assert it["rubric"] and abs(sum(r["points"] for r in it["rubric"]) - it["points"]) < 0.01
        assert it["validation"]["solver"]["agrees"] is True
    mc = [i for i in items if i["item_type"] == "multiple_choice"]
    assert mc and all(len(i["options"]) == 4 and i["answer"] == "A" for i in mc)
    # the rejected item was regenerated and then passed
    assert llm.generated[2] == 2 and llm.generated[1] == 1
    item2 = next(i for i in items if i["position"] == 2)
    assert "(v2)" in item2["question"] and item2["status"] == "ok"
    assert d["report"]["validation_rounds"][0]["sent_back"] == 1
    assert d["report"]["calibration"]["actual"] == d["report"]["calibration"]["target"]
    job = d["job"]
    assert job["status"] == "succeeded"
    assert [s["key"] for s in job["steps"]] == ["plan", "retrieve", "generate", "solve", "validate", "calibrate",
                                                "dedup", "rubric", "format"]
    # usage was logged per agent
    stats = (await client.get("/api/stats", headers=h)).json()
    agents = {u["agent"] for u in stats["usage"]}
    assert {"planner", "generator", "solver", "validator", "rubric"} <= agents


async def test_retries_are_capped(client, llm):
    llm.reject_once = set()

    orig = llm._validator  # noqa: SLF001

    def always_reject_slot_1(user, schema):
        out = orig(user, schema)
        for v in out["verdicts"]:
            if v["slot"] == 1:
                v["grounded"], v["issues"] = False, ["hallucinated"]
        return out

    llm._validator = always_reject_slot_1  # noqa: SLF001
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "quiz", num_items=3)
    it1 = next(i for i in d["items"] if i["position"] == 1)
    assert it1["status"] == "flagged" and "hallucinated" in it1["validation"]["issues"]
    assert llm.generated[1] == 3  # initial + max_generator_retries (2)


async def test_exam_versions(client, llm):
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "exam_versions", num_items=4, num_versions=3,
                        item_types=["multiple_choice", "short_answer"])
    versions = {}
    for it in d["items"]:
        versions.setdefault(it["version"], []).append(it)
    assert sorted(versions) == ["A", "B", "C"]
    assert all(len(v) == 4 for v in versions.values())
    b1 = next(i for i in versions["B"] if i["position"] == 1)
    assert b1["question"].startswith("[B]") and b1["group_key"] == "q1"
    # MC options are shuffled per version but the key stays consistent
    for it in versions["C"]:
        if it["item_type"] == "multiple_choice":
            correct = [o["label"] for o in it["options"] if o["correct"]]
            assert it["answer"] == ", ".join(correct)


async def test_simple_content_flashcards_and_summary(client, llm):
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "flashcards", num_items=6)
    cards = d["items"]
    assert len(cards) == 6 and all(c["kind"] == "flashcard" and c["answer"] for c in cards)
    assert all(c["citations"] for c in cards)
    assert llm.calls["generator"] == 0  # local 'simple' agent only
    d = await _generate(client, h, course, lids, "lecture_summary")
    assert d["items"] and d["items"][0]["kind"] == "section"
    d = await _generate(client, h, course, lids, "glossary", num_items=10)
    assert [i["question"] for i in d["items"]] == ["Learning rate", "Momentum"]
    d = await _generate(client, h, course, lids, "study_guide", num_items=3)
    assert d["items"][0]["extra"]["practice"]


async def test_solutions_and_rubric_from_existing_generation(client, llm):
    h, course, lids = await _course_with_lectures(client)
    exam = await _generate(client, h, course, lids, "homework", num_items=2)
    sol = await _generate(client, h, course, lids, "solutions", source_generation_id=exam["id"], prompt="")
    assert len(sol["items"]) == 2 and all(i["solution"] == "Step 1 … Step 2." for i in sol["items"])
    rub = await _generate(client, h, course, lids, "rubric",
                          prompt="1) Derive the SGD update.\n\n2) Explain momentum.")
    assert len(rub["items"]) == 2 and all(i["rubric"] for i in rub["items"])


async def test_generation_requires_ready_owned_lectures(client):
    h, course, lids = await _course_with_lectures(client)
    other = await register(client)
    r = await client.post("/api/generations", json={"course_id": course["id"], "lecture_ids": lids,
                                                    "content_type": "quiz"}, headers=other)
    assert r.status_code == 404


def test_inline_schema_keeps_fields_named_like_metadata():
    from app.llm.base import inline_json_schema

    s = inline_json_schema(Blueprint.model_json_schema())
    assert "title" in s["properties"] and "title" in s["required"]
    slot = s["properties"]["slots"]["items"]
    assert "$ref" not in str(s) and "topic" in slot["properties"]
    assert "title" not in slot  # metadata removed


def test_fallback_blueprint_spreads_topics_and_types():
    counts = difficulty_counts(6, {"easy": 30, "medium": 50, "hard": 20})
    bp = normalize_blueprint(Blueprint(title="t", slots=[]), 6, ["multiple_choice", "true_false", "short_answer"],
                             counts, None, ["A", "B", "C", "D"])
    assert [s.topic for s in bp.slots[:4]] == ["A", "B", "C", "D"]
    assert {s.item_type for s in bp.slots} == {"multiple_choice", "true_false", "short_answer"}
    assert all(s.points > 0 for s in bp.slots)


def test_source_ids_are_humanized():
    from app.services.persist import humanize_sources

    src = {"S1": {"lecture_title": "Optimization", "page_start": 4, "page_end": 5},
           "S2": {"lecture_title": "Optimization", "page_start": 7, "page_end": 7}}
    out = humanize_sources("According to [S1], the update is defined (S2). See S1, S2. Size S9 stays.", src)
    assert "[S1]" not in out and "(S2)" not in out
    assert "(Optimization, pp. 4–5)" in out and "(Optimization, p. 7)" in out and "S9" in out


def test_fix_math_adds_missing_backslashes_only_in_math():
    from app.services.persist import fix_math

    out = fix_math("Given theta and $theta_t - eta nabla L$ and $$\\frac{1}{n} sum_i x_i$$, beta stays.")
    assert out.startswith("Given theta and ")  # prose untouched
    assert "$\\theta_t - \\eta \\nabla L$" in out and "\\sum_i" in out and "\\\\frac" not in out
    assert out.endswith(", beta stays.")
