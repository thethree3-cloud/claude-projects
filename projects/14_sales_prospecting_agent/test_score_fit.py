import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from score_fit import compute_band, compute_score, score_fit

FLAT_SIGNALS = [
    {"industry": "Manufacturing & Food Processing", "term": "predictive maintenance", "weight": 25},
    {"industry": "Manufacturing & Food Processing", "term": "vibration analysis", "weight": 20},
    {"industry": "Mining & Power Generation", "term": "ISO 55000", "weight": 15},
]

PROFILE = {
    "industries": [
        {
            "name": "Manufacturing & Food Processing",
            "signals": [
                {"term": "predictive maintenance", "weight": 25},
                {"term": "vibration analysis", "weight": 20},
            ],
        },
        {
            "name": "Mining & Power Generation",
            "signals": [{"term": "ISO 55000", "weight": 15}],
        },
    ]
}


class ComputeScoreTests(unittest.TestCase):
    def test_sums_matched_weights(self):
        self.assertEqual(compute_score(["predictive maintenance", "vibration analysis"], FLAT_SIGNALS), 45)

    def test_unknown_term_is_ignored(self):
        self.assertEqual(compute_score(["predictive maintenance", "not-a-real-term"], FLAT_SIGNALS), 25)

    def test_score_caps_at_100(self):
        heavy_signals = [
            {"industry": "X", "term": "a", "weight": 60},
            {"industry": "X", "term": "b", "weight": 60},
        ]
        self.assertEqual(compute_score(["a", "b"], heavy_signals), 100)

    def test_no_matches_scores_zero(self):
        self.assertEqual(compute_score([], FLAT_SIGNALS), 0)


class ComputeBandTests(unittest.TestCase):
    def test_high_band(self):
        self.assertEqual(compute_band(70, False), "High")
        self.assertEqual(compute_band(100, False), "High")

    def test_medium_band(self):
        self.assertEqual(compute_band(40, False), "Medium")
        self.assertEqual(compute_band(69, False), "Medium")

    def test_low_band(self):
        self.assertEqual(compute_band(0, False), "Low")
        self.assertEqual(compute_band(39, False), "Low")

    def test_insufficient_information_overrides_score_to_unknown(self):
        self.assertEqual(compute_band(90, True), "Unknown")


class ScoreFitTests(unittest.TestCase):
    @patch("score_fit.get_client")
    def test_end_to_end_parses_matches_into_scored_result(self, mock_get_client):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = SimpleNamespace(
            content=[
                SimpleNamespace(
                    text=json.dumps(
                        {
                            "matches": [
                                {"term": "predictive maintenance", "evidence": "runs a predictive maintenance program"},
                                {"term": "vibration analysis", "evidence": "offers vibration analysis"},
                            ],
                            "insufficient_information": False,
                        }
                    )
                )
            ]
        )
        mock_get_client.return_value = mock_client

        result = score_fit("Test Co", "some research text", PROFILE)

        self.assertEqual(result["company_name"], "Test Co")
        self.assertEqual(result["score"], 45)
        self.assertEqual(result["band"], "Medium")
        self.assertEqual(len(result["matched_signals"]), 2)
        self.assertIn("predictive maintenance", result["fit_reason"])

    @patch("score_fit.get_client")
    def test_duplicate_term_in_matches_is_deduped(self, mock_get_client):
        # Regression test: found live that Claude can return the same term
        # multiple times in "matches" (citing separate evidence for it).
        # compute_score already dedupes internally, but matched_signals and
        # fit_reason used to list the term multiple times.
        mock_client = MagicMock()
        mock_client.messages.create.return_value = SimpleNamespace(
            content=[
                SimpleNamespace(
                    text=json.dumps(
                        {
                            "matches": [
                                {"term": "predictive maintenance", "evidence": "first quote"},
                                {"term": "predictive maintenance", "evidence": "second quote"},
                            ],
                            "insufficient_information": False,
                        }
                    )
                )
            ]
        )
        mock_get_client.return_value = mock_client

        result = score_fit("Test Co", "some research text", PROFILE)

        self.assertEqual(result["score"], 25)
        self.assertEqual(len(result["matched_signals"]), 1)
        self.assertEqual(result["fit_reason"], "Matched 1 of 3 signals: predictive maintenance")

    @patch("score_fit.get_client")
    def test_insufficient_information_drops_any_matches(self, mock_get_client):
        # Seen live on the web-search path: matches AND insufficient_information together,
        # which read as "Unknown" with a score of 70.
        mock_client = MagicMock()
        mock_client.messages.create.return_value = SimpleNamespace(content=[SimpleNamespace(text=json.dumps({
            "matches": [{"term": "predictive maintenance", "evidence": "query text"},
                        {"term": "vibration analysis", "evidence": "query text"}],
            "insufficient_information": True,
        }))])
        mock_get_client.return_value = mock_client
        result = score_fit("Invented Co", "some text", PROFILE)
        self.assertEqual((result["score"], result["band"], result["matched_signals"]), (0, "Unknown", []))
        self.assertEqual(result["fit_reason"], "Not enough information gathered to judge fit.")

    @patch("score_fit.get_client")
    def test_insufficient_information_yields_unknown_band(self, mock_get_client):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = SimpleNamespace(
            content=[
                SimpleNamespace(
                    text=json.dumps({"matches": [], "insufficient_information": True})
                )
            ]
        )
        mock_get_client.return_value = mock_client

        result = score_fit("Test Co", "vague text", PROFILE)

        self.assertEqual(result["band"], "Unknown")
        self.assertEqual(result["fit_reason"], "Not enough information gathered to judge fit.")


if __name__ == "__main__":
    unittest.main()
