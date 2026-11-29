"""v2.5 stream A: golden promotion, bounded few-shot retrieval, prompt registry, golden A/B benchmark."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.schemas.feedback import GoldenCase
from app.services.deepseek_client import MockDeepSeekClient
from app.services.few_shot_retriever import (
    HEADER,
    build_block,
    estimate_tokens,
    jaccard,
    retrieve,
    tags_from_text,
)
from tests.test_api import upload, wait_terminal


def case(cid, tags, lesson="Lees de verzinkdiepte onder het gatsymbool.", lines=None):
    return GoldenCase(case_id=cid, job_id=f"j{cid}", correction_id=1, version=2, filename="x.pdf", tags=tags,
                      operator_lesson=lesson, diff_lines=lines or ["hole counterbore.depth: AI read 5 -> verified 6.8"],
                      created_at=0.0)


def test_tags_from_text():
    t = tags_from_text("4x Ø6.6 THRU ⌴Ø11 ↧6.8  M8x1 ↧12  Ø10 H7  R5  1x45°  ISO 2768-mK  SECTION A-A", "pdf_drawing")
    assert {"thread", "fit", "counterbore", "chamfer", "radius", "iso2768", "through", "blind_depth", "pattern",
            "section_view", "source:pdf_drawing"} <= t
    assert "fit" not in tags_from_text("M8 M10 M12")  # threads are not fits


def test_retrieval_ranking_exclusion_and_token_cap():
    cases = [case("a", ["counterbore", "thread", "fit"]), case("b", ["slot", "radius"]),
             case("c", ["counterbore", "thread"]), case("nolesson", ["counterbore", "thread", "fit"], lesson=""),
             case("self", ["counterbore", "thread", "fit"])]
    got = retrieve(cases, {"counterbore", "thread", "fit"}, k=3, exclude={"self"})
    assert [c.case_id for c, _ in got] == ["a", "c"]  # no lesson / own case never retrieved, b shares nothing
    assert got[0][1] == jaccard({"counterbore", "thread", "fit"}, {"counterbore", "thread", "fit"})

    long = [case(f"L{i}", ["counterbore"], lesson="x" * 900, lines=["y" * 300] * 6) for i in range(5)]
    block, ids, tokens = build_block([(c, 1.0) for c in long], 1200)
    assert tokens <= 1200 and estimate_tokens(block) == tokens and 1 <= len(ids) < 5
    assert block.startswith(HEADER)
    assert build_block([(c, 1.0) for c in long], 10) == ("", [], 0)
    assert build_block([], 1200) == ("", [], 0)


def _correct_and_verify(client, job_id: str, spec: dict) -> int:
    cb = next(f for f in spec["features"] if f["type"] == "hole" and f.get("counterbore"))
    cb["counterbore"]["depth"] += 1.0
    assert client.patch(f"/api/jobs/{job_id}/spec", json=spec).status_code == 200
    assert client.post(f"/api/jobs/{job_id}/verify").status_code == 200
    rows = client.get("/api/feedback/corrections").json()["items"]
    return next(r["id"] for r in rows if r["job_id"] == job_id and r["action"] == "verified")


def test_promote_retrieve_and_prompt_registry(settings, fixtures_dir: Path):
    from fastapi.testclient import TestClient

    from app.main import create_app

    llm = MockDeepSeekClient([fixtures_dir])
    with TestClient(create_app(settings, llm=llm, use_process_pool=False)) as client:
        a = upload(client, fixtures_dir)
        cid = _correct_and_verify(client, a, wait_terminal(client, a)["part_spec"])
        r = client.post(f"/api/feedback/{cid}/promote",
                        json={"operator_lesson": "DIN 974 verzinkdiepte staat onder de gatdiameter.", "tags": ["DIN974"]})
        assert r.status_code == 201, r.text
        g = r.json()
        d = settings.data_dir / "golden_dataset" / g["case_id"]
        assert {p.name for p in d.iterdir()} >= {"source.pdf", "ai_spec.json", "verified_spec.json", "meta.json"}
        idx = json.loads((settings.data_dir / "golden_dataset" / "index.json").read_text(encoding="utf-8"))
        assert [c["case_id"] for c in idx["cases"]] == [g["case_id"]]
        assert "hole_counterbore_depth_changed" in g["tags"] and "din974" in g["tags"] and "counterbore" in g["tags"]
        assert any("counterbore.depth" in ln for ln in g["diff_lines"])
        assert client.post("/api/feedback/999999/promote", json={}).status_code == 404
        listed = client.get("/api/feedback/corrections").json()["items"]
        assert next(i for i in listed if i["id"] == cid)["golden_case_id"] == g["case_id"]

        # a new drawing with the same callouts gets the verified pitfall (bounded, text only)
        b = upload(client, fixtures_dir)
        job_b = wait_terminal(client, b)
        assert "Known Workshop Pitfalls" in llm.instructions[-1] and "DIN 974" in llm.instructions[-1]
        assert estimate_tokens(llm.instructions[-1]) <= settings.few_shot_max_tokens
        raw = client.get(f"/api/jobs/{b}").json()
        assert raw["status"] == "ready" and job_b["job_id"] == b

        # prompt registry: v2.1 adds its appendix and is recorded on the job
        assert [v["version"] for v in client.get("/api/prompts").json()["versions"]] == ["v2.0", "v2.1"]
        assert client.post("/api/prompts/v9/activate").status_code == 404
        assert client.post("/api/prompts/v2.1/activate").json()["versions"][1]["is_active"] is True
        c = upload(client, fixtures_dir)
        wait_terminal(client, c)
        assert "ADDITIONAL INSTRUCTIONS (v2.1)" in llm.instructions[-1]

    # hints switched off: no pitfall block
    off = settings.model_copy(update={"enable_few_shot_hints": False})
    llm2 = MockDeepSeekClient([fixtures_dir])
    with TestClient(create_app(off, llm=llm2, use_process_pool=False)) as client:
        j = upload(client, fixtures_dir)
        wait_terminal(client, j)
        assert "Known Workshop Pitfalls" not in llm2.instructions[-1]


def test_golden_ab_benchmark(settings, fixtures_dir: Path, tmp_path):
    """Two promoted cases; few-shot ON retrieves the *other* case (leave-one-out), OFF none; score recorded."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services import roundtrip_bench as rb

    with TestClient(create_app(settings, llm=MockDeepSeekClient([fixtures_dir]), use_process_pool=False)) as client:
        for _ in range(2):
            j = upload(client, fixtures_dir)
            cid = _correct_and_verify(client, j, wait_terminal(client, j)["part_spec"])
            assert client.post(f"/api/feedback/{cid}/promote", json={"operator_lesson": "Verzinkdiepte!"}).status_code == 201

    args = rb.parse_args(["--n", "0", "--no-fixtures", "--include-golden", "--few-shot", "on,off", "--no-critic",
                          "--record-score", "--out", str(tmp_path / "bench")])
    root = asyncio.run(rb.run(args, settings))
    rep = json.loads((root / "report.json").read_text(encoding="utf-8"))
    on, off = rep["variants"]["base-fewshot-on"]["golden"], rep["variants"]["base-fewshot-off"]["golden"]
    assert on["cases"] == off["cases"] == 2
    assert on["few_shot_cases"] == 2 and off["few_shot_cases"] == 0
    assert on["recall"] == 1.0  # oracle replays the verified spec: harness check
    for r in rep["cases"]["base-fewshot-on"]:
        assert r["few_shot_ids"] and all(r["case"] not in fid for fid in r["few_shot_ids"])
    assert "Golden dataset" in (root / "report.md").read_text(encoding="utf-8")
    from app.services.prompt_registry import load_prompts

    score = load_prompts(settings).active.last_benchmark_score
    assert score and set(score["variants"]) == {"base-fewshot-on", "base-fewshot-off"}
    _ = argparse  # noqa
