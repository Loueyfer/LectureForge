"""Review editor operations, regeneration, question bank, coverage map and PDF export."""

from app.export.typst_export import compile_pdf
from tests.test_agents import _course_with_lectures, _generate
from tests.conftest import run_jobs


async def test_edit_regenerate_revert(client, llm):
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "quiz", num_items=3, item_types=["multiple_choice"])
    item = d["items"][0]
    # rich-text edit
    r = await client.patch(f"/api/items/{item['id']}", headers=h, json={
        "question": "**Edited** question with $\\alpha$?",
        "options": [{"text": "x", "correct": False}, {"text": "y", "correct": True}]})
    assert r.status_code == 200
    assert r.json()["answer"] == "B" and r.json()["options"][1]["label"] == "B"
    # regenerate a single item ("make this harder")
    r = await client.post(f"/api/items/{item['id']}/regenerate", json={"instruction": "Make this harder"}, headers=h)
    assert r.status_code == 202
    await run_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}", headers=h)).json()
    assert job["status"] == "succeeded", job["error"]
    new = (await client.get(f"/api/generations/{d['id']}", headers=h)).json()["items"][0]
    assert new["question"].startswith("HARDER:") and new["difficulty"] == "hard" and new["citations"]
    # revert to the edited version
    r = await client.post(f"/api/items/{item['id']}/revert", headers=h)
    assert r.json()["question"].startswith("**Edited**")
    # reorder + delete
    ids = [i["id"] for i in d["items"] if i["version"] == "A"]
    assert (await client.post(f"/api/generations/{d['id']}/reorder", json={"item_ids": ids[::-1]},
                              headers=h)).status_code == 204
    assert (await client.delete(f"/api/items/{ids[0]}", headers=h)).status_code == 204


async def test_question_bank_and_duplicate_detection(client, llm):
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "quiz", num_items=2)
    item = d["items"][0]
    r = await client.post("/api/bank", json={"item_id": item["id"], "tags": ["sgd", "midterm"]}, headers=h)
    assert r.status_code == 201
    bq = r.json()
    assert (await client.get("/api/bank?q=Question", headers=h)).json()[0]["id"] == bq["id"]
    assert (await client.get("/api/bank?tag=midterm", headers=h)).json()
    assert (await client.get("/api/bank/tags", headers=h)).json() == ["midterm", "sgd"]
    sem = (await client.get(f"/api/bank?q={item['question'][:40]}&semantic=true", headers=h)).json()
    assert sem and sem[0]["id"] == bq["id"]
    # the next generation produces the same question text -> flagged as duplicate of the bank question
    d2 = await _generate(client, h, course, lids, "quiz", num_items=2)
    dup = next(i for i in d2["items"] if i["position"] == 1)
    assert dup["duplicate"].get("kind") == "bank" and dup["duplicate"]["bank_question_id"] == bq["id"]
    # reuse a bank question in a new generation
    d3 = await _generate(client, h, course, lids, "quiz", num_items=3, include_bank_question_ids=[bq["id"]])
    assert sum(1 for i in d3["items"] if i["validation"].get("from_bank")) == 1 and len(d3["items"]) == 3
    # add from bank in the editor
    r = await client.post(f"/api/generations/{d['id']}/items", json={"bank_question_id": bq["id"]}, headers=h)
    assert r.status_code == 201
    assert (await client.delete(f"/api/bank/{bq['id']}", headers=h)).status_code == 204


async def test_coverage_map(client, llm):
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "quiz", num_items=3)
    cov = (await client.get(f"/api/generations/{d['id']}/coverage", headers=h)).json()
    assert len(cov["lectures"]) == 2
    statuses = [t["status"] for lec in cov["lectures"] for t in lec["topics"]]
    assert statuses and set(statuses) <= {"covered", "partial", "missed"}
    assert cov["summary"]["total"] == len(statuses)
    assert "covered" in statuses or "partial" in statuses  # items cite page ranges of topics
    course_cov = (await client.get(f"/api/courses/{course['id']}/coverage", headers=h)).json()
    assert course_cov["summary"]["total"] == len(statuses)


async def test_pdf_export_student_and_key(client, llm):
    h, course, lids = await _course_with_lectures(client)
    d = await _generate(client, h, course, lids, "exam_versions", num_items=3, num_versions=2,
                        item_types=["multiple_choice", "problem"])
    for variant in ("student", "key"):
        for version in ("A", "B", "all"):
            r = await client.get(f"/api/generations/{d['id']}/export?variant={variant}&version={version}", headers=h)
            assert r.status_code == 200, r.text
            assert r.content.startswith(b"%PDF") and len(r.content) > 3000
            assert "attachment" in r.headers["content-disposition"]
    fc = await _generate(client, h, course, lids, "flashcards", num_items=4)
    r = await client.get(f"/api/generations/{fc['id']}/export?variant=key", headers=h)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    sg = await _generate(client, h, course, lids, "study_guide", num_items=2)
    r = await client.get(f"/api/generations/{sg['id']}/export", headers=h)
    assert r.status_code == 200


def test_pdf_unicode_and_math():
    labels = {k: k for k in ("name", "student_id", "question_short", "points_short", "score", "total", "duration",
                             "minutes", "questions", "instructions", "answer", "solution", "rubric", "sources",
                             "answer_key", "version", "front", "back", "key_terms", "practice", "page")}
    item = {"number": 1, "type": "problem", "topic": "", "points": 4.0, "points_text": "4",
            "question": "Berechnen Sie $\\nabla_\\theta L = \\frac{1}{n}\\sum_i x_i$ — Übung für Größen. 中文 Ελληνικά العربية",
            "options": [], "answer": "$x^2$", "solution": "Schritt 1: $$\\int_0^1 x\\,dx = \\tfrac12$$",
            "rubric": [{"criterion": "Ansatz", "description": "", "points_text": "4"}], "sources": "L1, S. 2",
            "lines": 3, "key_terms": [], "practice": []}
    doc = {"kind": "assessment", "variant": "key", "lang": "de", "labels": labels, "title": "Klausur Ü",
           "course": {"title": "Maschinelles Lernen", "code": "ML", "term": "WS"}, "professor": "Prof. Müller",
           "institution": "TU", "instructions": "", "duration": 90, "total_points": 4, "total_points_label": "4",
           "item_count": 1, "version_count": 1, "footer": "", "versions": [{"label": "A", "items": [item]}]}
    pdf = compile_pdf(doc)
    assert pdf.startswith(b"%PDF")
    # broken LaTeX must not break the export (safe-mode fallback)
    item["question"] = "Broken $\\frac{1}{$ math"
    assert compile_pdf(doc).startswith(b"%PDF")
