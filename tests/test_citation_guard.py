"""Guard tests for the citation detector's retraction-in-metascience-context cap."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors.citations import (
    evaluate_citation,
    is_metascience_retraction_context,
)
from litmus.models import CitationRecord, ConfidenceTier

_RETRACTED_CROSSREF = {
    "message": {
        "title": ["Ileal-lymphoid-nodular hyperplasia"],
        "updated-by": [
            {
                "DOI": "10.1016/s0140-6736(10)60175-4",
                "type": "retraction",
                "source": "retraction-watch",
                "updated": {"date-parts": [[2010, 2, 6]]},
            }
        ],
    }
}

_ZOMBIE_CITATION = CitationRecord(
    raw_text="Wakefield et al., 1998",
    doi="10.1016/s0140-6736(97)11096-0",
    title="Ileal-lymphoid-nodular hyperplasia",
)


class TestCitationGuard(unittest.TestCase):
    def test_retracted_citation_in_research_integrity_paper_is_capped(self) -> None:
        finding = evaluate_citation(
            _ZOMBIE_CITATION,
            crossref_payload=_RETRACTED_CROSSREF,
            location="Ref 12",
            paper_title=(
                "An investigation into the unreliability of published RCTs "
                "in the journal Phytotherapy Research"
            ),
            paper_journal="Research Integrity and Peer Review",
        )
        assert finding is not None
        self.assertEqual(finding.code, "RETRACTED_CITED_IN_META_STUDY")
        self.assertEqual(finding.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(finding.public_eligible)
        self.assertIn("research integrity", finding.proof["meta_study_terms"])
        self.assertIn("unreliability", finding.proof["meta_study_terms"])

    def test_retracted_citation_in_normal_clinical_paper_stays_verified(self) -> None:
        finding = evaluate_citation(
            _ZOMBIE_CITATION,
            crossref_payload=_RETRACTED_CROSSREF,
            location="Ref 3",
            paper_title=(
                "Echinacea for the prevention of the common cold: "
                "a randomized controlled trial"
            ),
            paper_journal="Phytotherapy Research",
            paper_abstract="Background: herbal interventions are widely used.",
        )
        assert finding is not None
        self.assertEqual(finding.code, "RETRACTED_CITED")
        self.assertEqual(finding.tier, ConfidenceTier.VERIFIED_ANOMALY)
        self.assertTrue(finding.public_eligible)
        self.assertNotIn("meta_study_terms", finding.proof)

    def test_openalex_retraction_also_capped_in_meta_context(self) -> None:
        finding = evaluate_citation(
            _ZOMBIE_CITATION,
            crossref_payload=None,
            openalex_payload={"is_retracted": True, "title": _ZOMBIE_CITATION.title},
            location="Ref 4",
            paper_title="A large-scale audit of published retraction notices",
            paper_journal="Scientometrics",
        )
        assert finding is not None
        self.assertEqual(finding.code, "RETRACTED_CITED_IN_META_STUDY")
        self.assertEqual(finding.tier, ConfidenceTier.NEEDS_HUMAN_REVIEW)
        self.assertFalse(finding.public_eligible)
        self.assertEqual(
            finding.proof["meta_study_terms"],
            ["scientometrics", "retraction", "audit of published"],
        )

    def test_metascience_context_helper_is_pure_and_word_bounded(self) -> None:
        hit, terms = is_metascience_retraction_context(
            paper_title="Patterns of scientific misconduct in paper mill manuscripts",
            paper_journal="Accountability in Research",
        )
        self.assertTrue(hit)
        self.assertEqual(
            terms,
            ("accountability in research", "paper mill", "scientific misconduct"),
        )

        miss, empty = is_metascience_retraction_context(
            paper_title="Crystal structure of hen egg-white lysozyme",
            paper_journal="Acta Crystallographica Section D",
            paper_abstract="X-ray diffraction at 2.1 angstrom resolution.",
        )
        self.assertFalse(miss)
        self.assertEqual(empty, ())

        self.assertEqual(is_metascience_retraction_context(), (False, ()))

        # No substring false-positives: word boundaries must hold.
        miss2, empty2 = is_metascience_retraction_context(
            paper_title="An audit of unpublished laboratory notebooks",
            paper_journal="",
        )
        self.assertFalse(miss2)
        self.assertEqual(empty2, ())


if __name__ == "__main__":
    unittest.main()
