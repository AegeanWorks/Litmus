"""Deterministic forensic detectors for Litmus."""

from litmus.detectors.duplicates import detect_duplicate_blocks
from litmus.detectors.grim import check_grim, check_grim_percentage, check_grimmer
from litmus.detectors.images import detect_image_anomalies
from litmus.detectors.prng import default_seed_bank, detect_prng_in_table
from litmus.detectors.statcheck import check_test_statistic

__all__ = [
    "check_grim",
    "check_grim_percentage",
    "check_grimmer",
    "check_test_statistic",
    "default_seed_bank",
    "detect_duplicate_blocks",
    "detect_image_anomalies",
    "detect_prng_in_table",
]
