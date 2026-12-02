from rca_investigator.docsim import (
    DOMAINS,
    generate_document,
    generate_documents,
    score_document_report,
)
from rca_investigator.documents import document_from_text, investigate_documents, similar_names


def test_documents_are_repeatable_and_cover_every_setting():
    a, b = generate_documents(8, seed=3), generate_documents(8, seed=3)
    assert [d.text for d in a] == [d.text for d in b]
    assert {d.domain for d in a} == set(DOMAINS)
    assert all(d.truth["expected_verdict"] in {"sufficient", "partial", "insufficient"}
               for d in a)


def test_the_truth_is_written_in_the_document():
    doc = generate_document("D1", "cold_store", seed=5, trigger="worn_part",
                            detection="group_typo", certainty="pending")
    t = doc.truth
    assert t["machines"][1] in doc.text and "laboratory results were not available" in doc.text
    assert t["wrong_group"] in doc.text and "ROUTE_NOT_FOUND" in doc.text
    assert (t["group"], t["wrong_group"]) in similar_names(doc.text) or \
        (t["wrong_group"], t["group"]) in similar_names(doc.text)


class Answer:
    """A fake model that names the true causes from the document."""

    def __init__(self, truth):
        self.truth = truth

    def chat_json(self, prompt, json_schema, system=None):
        lines = [ln.split()[0] for ln in prompt.splitlines()
                 if ln.startswith("F") and (self.truth["machines"][1] in ln
                                            or "ROUTE_NOT_FOUND" in ln)]
        return {"what_happened": "It broke.",
                "contributing_factors": [
                    {"description": f"{self.truth['machines'][1]} did not restart",
                     "category": "infrastructure", "confidence": 0.9,
                     "why_chain": ["worn part"], "evidence_ids": lines[:4]},
                    {"description": "Alerts went to a group that does not exist",
                     "category": "config_change", "confidence": 0.8,
                     "why_chain": [f"{self.truth['wrong_group']} replaced the real group"],
                     "evidence_ids": lines[-2:]}],
                "ruled_out": [], "actions": []}


def test_scoring_a_good_answer():
    doc = generate_document("D2", "water_pumping", seed=8, trigger="worn_part",
                            detection="group_typo", certainty="pending")
    report = investigate_documents("Why?", [document_from_text("d.txt", doc.text)],
                                   Answer(doc.truth))
    score = score_document_report(report, doc.truth)
    assert score["trigger_top"] and score["detection_found"] and score["typo_named"]
    assert not score["herring_blamed"] and score["ids_invented"] == 0
    assert score["verdict"] == "partial" and score["verdict_ok"]


def test_ideal_answers_make_good_training_examples_and_the_judge_agrees():
    import json

    from rca_investigator.docsim import training_example

    for doc in generate_documents(12, seed=7):
        example, report = training_example(doc)
        roles = [m["role"] for m in example["messages"]]
        assert roles == ["system", "user", "assistant"]
        answer = json.loads(example["messages"][2]["content"])
        assert answer["trigger_shown"] == (doc.truth["certainty"] != "missing")
        score = score_document_report(report, doc.truth)
        assert score["verdict_ok"] and score["detection_found"] and not score["herring_blamed"]
