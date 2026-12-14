"""Scripted, deterministic stand-in for Gemini/Qwen used by the tests. It reads the real prompts produced by
the agents, so the tests exercise prompt construction, parsing, validation and routing end-to-end."""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from app.llm.base import Message

EN_DE = {"gradient descent": "Gradientenabstieg", "learning rate": "Lernrate", "step size": "Schrittweite",
         "backpropagation": "Backpropagation", "chain rule": "Kettenregel", "regularization": "Regularisierung",
         "overfitting": "Überanpassung", "weights": "Gewichte"}


def _props(schema: dict | None) -> set[str]:
    return set((schema or {}).get("properties", {}).keys())


def _item_props(schema: dict | None, key: str) -> set[str]:
    try:
        return set(schema["properties"][key]["items"]["properties"].keys())  # type: ignore[index]
    except (KeyError, TypeError):
        return set()


class ScriptedLLM:
    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.reject_once: set[int] = set()  # validator rejects these slots on their first validation
        self._rejected: set[int] = set()
        self.generated: Counter[int] = Counter()  # slot -> times generated
        self.invalid_json_once: set[str] = set()  # agents that first return broken JSON
        self.fail_models: set[str] = set()  # model names that raise (to test fallback)

    def __call__(self, agent: str, messages: list[Message], schema: dict | None) -> Any:
        self.calls[agent] += 1
        if agent in self.invalid_json_once:
            self.invalid_json_once.discard(agent)
            return '{"this is": not valid json'
        user = "\n".join(m.content for m in messages if m.role == "user")
        handler = getattr(self, f"_{agent}", None)
        if handler is None:
            return "ok"
        return handler(user, schema)

    # ------------------------------------------------------------------ ingestion
    def _vision(self, user: str, schema):
        if "LaTeX" in user and "ONLY" in user:
            return "\\frac{a}{b}"
        return "# Momentum Methods\nNesterov accelerated gradient looks ahead before stepping."

    def _topics(self, user: str, schema):
        n = int(m.group(1)) if (m := re.search(r"\((\d+) pages", user)) else 1
        names = re.findall(r"\] (.*?) ::", user)
        first = names[0].split(" / ")[0] if names else "Introduction"
        return {"topics": [{"name": first, "summary": f"About {first}.", "page_start": 1, "page_end": 1},
                           {"name": "Further concepts", "summary": "Other material.", "page_start": min(2, n),
                            "page_end": n}]}

    def _query_translator(self, user: str, schema):
        q = user.split("Query:", 1)[-1].strip()
        if "German" in user:
            out = q.lower()
            for en, de in EN_DE.items():
                out = out.replace(en, de)
            return {"translations": [out]}
        return {"translations": [q]}

    # ------------------------------------------------------------------ assessment
    def _planner(self, user: str, schema):
        if "problems" in _props(schema):
            text = user.split("Return JSON")[0]
            probs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
            return {"problems": [{"text": p, "points": 4} for p in probs]}
        n = int(re.search(r"exactly (\d+)", user).group(1))
        types = re.findall(r"^  - (\w+): ", user, re.M) or ["short_answer"]
        topics = re.findall(r"^  - ([^:(\n]+?)(?: \(pp\.|:|$)", user, re.M)
        topics = [t for t in topics if t not in types] or ["Gradient Descent"]
        diffs = ["easy", "medium", "hard"]
        slots = [{"slot": i + 1, "topic": topics[i % len(topics)], "focus": f"aspect {i + 1}",
                  "search_query": topics[i % len(topics)], "item_type": types[i % len(types)],
                  "difficulty": diffs[i % 3], "bloom_level": ["remember", "apply", "analyze"][i % 3], "points": 2}
                 for i in range(n)]
        return {"title": "Test Exam", "instructions": "Answer all questions.", "slots": slots, "notes": ""}

    def _generator(self, user: str, schema):
        items = []
        for m in re.finditer(r"- slot (\d+): type=(\w+).*?topic=\"(.*?)\".*?difficulty=(\w+); bloom=(\w+); "
                             r"points=([\d.]+); sources: (.*)", user):
            slot, itype, topic, diff, bloom, pts, srcs = m.groups()
            items.append(self._item(int(slot), itype, topic, diff, bloom, float(pts), re.findall(r"S\d+", srcs)))
        if not items and "CURRENT ITEM" in user:  # single-item regeneration
            itype = re.search(r"type (\w+)", user).group(1)
            items.append(self._item(1, itype, "Regenerated", "hard", "analyze", 2, re.findall(r"\[(S\d+)\]", user)[:2],
                                    prefix="HARDER: "))
        return {"items": items}

    def _item(self, slot: int, itype: str, topic: str, diff: str, bloom: str, pts: float, sids: list[str],
              prefix: str = "") -> dict:
        self.generated[slot] += 1
        q = f"{prefix}Question {slot} (v{self.generated[slot]}) about {topic}? [difficulty={diff}; bloom={bloom}]"
        item = {"slot": slot, "item_type": itype, "topic": topic, "question": q, "answer": "42",
                "solution": f"Because of the lecture material on {topic}, the answer is $x = 42$.", "points": pts,
                "difficulty": diff, "bloom_level": bloom, "source_ids": sids[:2]}
        if itype in ("multiple_choice", "multiple_select", "true_false"):
            n = 2 if itype == "true_false" else 4
            item["options"] = [{"label": chr(65 + i), "text": f"Option {chr(65 + i)}", "correct": i == 0}
                               for i in range(n)]
            item["answer"] = "A"
        return item

    def _solver(self, user: str, schema):
        props = _props(schema)
        if "results" in props:
            return {"results": [{"slot": int(s), "agrees": True, "explanation": "same"}
                                for s in re.findall(r"^slot (\d+): QUESTION", user, re.M)]}
        if "solution" in _item_props(schema, "solutions"):
            return {"solutions": [{"slot": int(s), "answer": "Worked answer", "solution": "Step 1 … Step 2.",
                                   "source_ids": ["S1"]} for s in re.findall(r"^slot (\d+) \(", user, re.M)]}
        sols = []
        for s, t in re.findall(r"^slot (\d+) \[(\w+)\]", user, re.M):
            closed = t in ("multiple_choice", "multiple_select", "true_false")
            sols.append({"slot": int(s), "answer": "A" if closed else "42", "selected_options": ["A"] if closed else [],
                         "reasoning": "From the sources."})
        return {"solutions": sols}

    def _validator(self, user: str, schema):
        verdicts = []
        for s in re.findall(r'"slot": (\d+)', user):
            slot = int(s)
            reject = slot in self.reject_once and slot not in self._rejected
            if reject:
                self._rejected.add(slot)
            verdicts.append({"slot": slot, "grounded": not reject, "correct": True, "clear": True,
                             "issues": ["Not supported by the sources."] if reject else [], "suggestion": ""})
        return {"verdicts": verdicts}

    def _calibrator(self, user: str, schema):
        out = []
        for block in re.split(r"\n\n(?=slot \d+ \[)", user):
            m = re.search(r"slot (\d+) \[", block)
            d = re.search(r"\[difficulty=(\w+); bloom=(\w+)\]", block)
            if m:
                out.append({"slot": int(m.group(1)), "difficulty": d.group(1) if d else "medium",
                            "bloom_level": d.group(2) if d else "understand", "rationale": "as designed"})
        return {"items": out}

    def _rubric(self, user: str, schema):
        rubrics = []
        for line in user.splitlines():
            if line.startswith("{") and '"slot"' in line:
                d = json.loads(line)
                p = float(d["points"])
                rubrics.append({"slot": d["slot"], "criteria": [
                    {"criterion": "Correct method", "points": p / 2, "description": "uses the right approach"},
                    {"criterion": "Correct result", "points": p / 2, "description": "final answer"}]})
        return {"rubrics": rubrics}

    def _variants(self, user: str, schema):
        versions = re.search(r"Create versions ([A-Z, ]+) for", user).group(1).replace(" ", "").split(",")
        items = []
        for line in user.splitlines():
            if line.startswith("{") and '"slot"' in line:
                d = json.loads(line)
                vs = []
                for v in versions:
                    var = {"version": v, "question": f"[{v}] {d['question']}", "answer": d["answer"],
                           "solution": d["solution"], "options": d.get("options", [])}
                    vs.append(var)
                items.append({"slot": d["slot"], "variants": vs})
        return {"items": items}

    def _duplicate(self, user: str, schema):
        qs = re.findall(r"Question \d:\n(.*?)(?:\n\n|$)", user, re.S)
        norm = [re.sub(r"\(v\d+\)", "", q).strip() for q in qs]
        same = len(norm) == 2 and norm[0] == norm[1]
        return {"same": same, "reason": "same wording" if same else "different"}

    # ------------------------------------------------------------------ simple content
    def _simple(self, user: str, schema):
        props = _props(schema)
        if "cards" in props:
            n = int(m.group(1)) if (m := re.search(r"Create exactly (\d+) flashcards", user)) else 3
            return {"cards": [{"front": f"Front {i}", "back": f"Back {i}", "topic": "T", "source_ids": ["S1"]}
                              for i in range(n)]}
        if "terms" in props:
            return {"terms": [{"term": "Learning rate", "definition": "Step size of gradient descent.",
                               "source_ids": ["S1"]},
                              {"term": "Momentum", "definition": "Average of past gradients.", "source_ids": ["S2"]}]}
        if "sections" in props and "key_points" in _item_props(schema, "sections"):
            topics = re.findall(r'"([^"]+)"', user.split("for each topic:")[-1].split(".")[0])
            return {"sections": [{"topic": t, "key_points": "- point", "key_terms": ["term"],
                                  "practice": [{"question": "Q?", "answer": "A."}], "source_ids": ["S1"]}
                                 for t in topics]}
        if "sections" in props:
            return {"sections": [{"heading": "Overview", "content": "Summary with $a^2+b^2=c^2$.",
                                  "source_ids": ["S1"]}]}
        if "question" in props:
            return {"question": "Rewritten card front", "answer": "Rewritten back"}
        return {}
