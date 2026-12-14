"""End-to-end smoke test against a running stack (real models).

    python scripts/e2e_smoke.py --api http://localhost:8000 --pdf samples/a.pdf --pdf samples/b.pdf

Registers a throwaway professor, creates a course, uploads PDFs, waits for ingestion, generates content,
checks citations/validation, fetches the coverage map and exports PDFs to --out.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

import httpx


def wait_job(c: httpx.Client, job_id: str, label: str, timeout: float = 3600) -> dict:
    t0, last = time.time(), ""
    while time.time() - t0 < timeout:
        j = c.get(f"/api/jobs/{job_id}").json()
        line = f"[{label}] {j['status']:<9} {j['progress'] * 100:5.1f}%  {j['message'][:90]}"
        if line != last:
            print(line, flush=True)
            last = line
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(2)
    raise TimeoutError(label)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--pdf", action="append", required=True)
    ap.add_argument("--out", default="e2e_out")
    ap.add_argument("--types", default="quiz,flashcards")
    ap.add_argument("--items", type=int, default=5)
    ap.add_argument("--language", default="en")
    ap.add_argument("--prompt", default="")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    c = httpx.Client(base_url=args.api, timeout=120)
    r = c.post("/api/auth/register", json={"email": f"e2e-{uuid.uuid4().hex[:6]}@example.org",
                                          "password": "E2e-test-passw0rd", "full_name": "Prof. E2E"})
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    c.cookies.clear()
    course = c.post("/api/courses", json={"title": "Machine Learning (E2E)", "code": "ML-E2E",
                                          "language": args.language}).json()
    lecture_ids = []
    t0 = time.time()
    for p in args.pdf:
        up = c.post(f"/api/courses/{course['id']}/lectures",
                    files={"file": (Path(p).name, Path(p).read_bytes(), "application/pdf")})
        up.raise_for_status()
        lec = up.json()["lecture"]
        lecture_ids.append(lec["id"])
        j = wait_job(c, lec["job_id"], f"ingest {Path(p).name}")
        if j["status"] != "succeeded":
            print("INGESTION FAILED:", j["error"])
            return 1
    print(f"ingestion took {time.time() - t0:.0f}s")
    for lid in lecture_ids:
        lec = c.get(f"/api/lectures/{lid}").json()
        topics = c.get(f"/api/lectures/{lid}/topics").json()
        print(f"  {lec['title']}: lang={lec['language']} ({lec['language_confidence']}), pages={lec['page_count']}, "
              f"meta={lec['meta']}")
        for tp in topics:
            print(f"     topic p.{tp['page_start']}-{tp['page_end']}: {tp['name']}")
        pages = c.get(f"/api/lectures/{lid}/pages").json()
        for pg in pages:
            if pg["source"] == "vision" or "[Figure" in pg["text"]:
                print(f"     p.{pg['page_number']} [{pg['source']}]: {pg['text'][:300]!r}")

    ok = True
    for ct in args.types.split(","):
        t1 = time.time()
        g = c.post("/api/generations", json={
            "course_id": course["id"], "lecture_ids": lecture_ids, "content_type": ct, "language": args.language,
            "prompt": args.prompt, "options": {"num_items": args.items, "num_versions": 2}}).json()
        if "id" not in g:
            print("generation request failed:", g)
            return 1
        j = wait_job(c, g["job_id"], ct, timeout=5400)
        d = c.get(f"/api/generations/{g['id']}").json()
        print(f"== {ct}: {d['status']} in {time.time() - t1:.0f}s, items={len(d['items'])}, error={d['error']}")
        if d["status"] != "ready":
            ok = False
            continue
        for it in d["items"][:12]:
            cites = "; ".join(f"{x['lecture_title']} p.{x['page_start']}" for x in it["citations"])
            v = it["validation"]
            print(f"  [{it['version']}{it['position']}] {it['item_type']} {it['difficulty']}/{it['bloom_level']} "
                  f"{it['points']}pts status={it['status']} grounded={v.get('grounded')} "
                  f"solver={v.get('solver', {}).get('agrees')} | {cites}")
            print(f"      Q: {it['question'][:220]!r}")
            if it["options"]:
                print("      options:", [(o["label"], o["text"][:40], o["correct"]) for o in it["options"]])
            print(f"      A: {it['answer'][:160]!r}")
            if not it["citations"]:
                print("      !! no citations")
        print("  report:", {k: v for k, v in d["report"].items() if k != "models"})
        cov = c.get(f"/api/generations/{g['id']}/coverage").json()
        print("  coverage:", cov["summary"])
        for lec in cov["lectures"]:
            for tp in lec["topics"]:
                best = max((i["similarity"] for i in tp["items"]), default=0)
                print(f"     {tp['status']:<8} score={tp['score']:.2f} best_sim={best:.2f} p.{tp['page_start']}-{tp['page_end']} {tp['name']}")
        for variant in ("student", "key"):
            pdf = c.get(f"/api/generations/{g['id']}/export", params={"variant": variant, "version": "A"})
            if pdf.status_code != 200 or not pdf.content.startswith(b"%PDF"):
                print("  export failed", variant, pdf.status_code, pdf.text[:300])
                ok = False
            else:
                (out / f"{ct}-{variant}.pdf").write_bytes(pdf.content)
        print(f"  exported to {out}")
    usage = c.get("/api/stats").json()["usage"]
    for u in usage:
        print(f"  usage {u['agent']:<16} {u['provider']}:{u['model']:<24} calls={u['calls']:<4} "
              f"in={u['prompt_tokens']:<7} out={u['completion_tokens']:<6} fail={u['failures']}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
