"""Offline tests for JATS rowspan/colspan alignment and pooled summary-row filtering."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litmus.detectors import check_grim, detect_duplicate_blocks
from litmus.jats import extract_jats_tables, extract_table_grim_triples
from litmus.models import PaperTable
from litmus.parse import extract_numeric_column, is_summary_label, is_summary_row

_ROWSPAN_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov/ns/1.0">
  <body>
    <table-wrap id="tbl3">
      <label>Table 3</label>
      <caption><title>In vitro gas production kinetics</title></caption>
      <table>
        <thead>
          <tr>
            <th rowspan="2">Parameters</th>
            <th rowspan="2">Season</th>
            <th colspan="3">Morphology</th>
            <th rowspan="2">Overall Mean</th>
            <th rowspan="2">SEM</th>
            <th colspan="3">P-value</th>
          </tr>
          <tr>
            <th>Twigs</th>
            <th>Branches</th>
            <th>Barks</th>
            <th>M</th>
            <th>S</th>
            <th>M &#x00D7; S</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td rowspan="4">3 h</td><td>Dry</td>
            <td>7.40b</td><td>7.40b</td><td>8.40b</td><td>7.73b</td><td>0.21</td>
            <td rowspan="4">0.296</td><td rowspan="4">&lt;0.001</td><td rowspan="4">0.036</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>12.00a</td><td>11.00a</td><td>11.00a</td><td>11.33a</td><td>0.21</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>9.70a</td><td>9.20a</td><td>9.70a</td><td>9.53</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.25</td><td>0.25</td><td>0.25</td><td></td><td></td>
          </tr>
          <tr>
            <td rowspan="4">6 h</td><td>Dry</td>
            <td>12.00c</td><td>12.00c</td><td>15.40b</td><td>13.13b</td><td>0.23</td>
            <td rowspan="4">&lt;0.001</td><td rowspan="4">&lt;0.001</td><td rowspan="4">&lt;0.001</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>21.40a</td><td>20.40a</td><td>21.40a</td><td>21.07a</td><td>0.23</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>16.70b</td><td>16.20b</td><td>18.40a</td><td>17.10</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.28</td><td>0.28</td><td>0.28</td><td></td><td></td>
          </tr>
          <tr>
            <td rowspan="4">9 h</td><td>Dry</td>
            <td>17.40d</td><td>18.40d</td><td>24.00c</td><td>19.93b</td><td>0.39</td>
            <td rowspan="4">&lt;0.001</td><td rowspan="4">&lt;0.001</td><td rowspan="4">0.037</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>31.00b</td><td>31.00b</td><td>34.00a</td><td>32.00a</td><td>0.39</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>24.20b</td><td>24.70b</td><td>29.00a</td><td>25.97</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.48</td><td>0.48</td><td>0.48</td><td></td><td></td>
          </tr>
          <tr>
            <td rowspan="4">12 h</td><td>Dry</td>
            <td>24.00c</td><td>26.40bc</td><td>28.40b</td><td>26.27b</td><td>0.51</td>
            <td rowspan="4">0.115</td><td rowspan="4">&lt;0.001</td><td rowspan="4">0.031</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>42.00a</td><td>42.00a</td><td>41.40a</td><td>41.80a</td><td>0.51</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>33.00a</td><td>34.20a</td><td>34.90a</td><td>34.03</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.51</td><td>0.51</td><td>0.51</td><td></td><td></td>
          </tr>
          <tr>
            <td rowspan="4">24 h</td><td>Dry</td>
            <td>30.00b</td><td>31.00b</td><td>33.00a</td><td>31.33b</td><td>0.60</td>
            <td rowspan="4">&lt;0.001</td><td rowspan="4">&lt;0.001</td><td rowspan="4">0.041</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>45.00a</td><td>44.00a</td><td>46.00a</td><td>45.00a</td><td>0.60</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>37.50a</td><td>37.50a</td><td>39.50a</td><td>38.17</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.60</td><td>0.60</td><td>0.60</td><td></td><td></td>
          </tr>
          <tr>
            <td rowspan="4">48 h</td><td>Dry</td>
            <td>33.00b</td><td>34.00b</td><td>36.00a</td><td>34.33b</td><td>0.70</td>
            <td rowspan="4">&lt;0.001</td><td rowspan="4">&lt;0.001</td><td rowspan="4">0.052</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>48.00a</td><td>47.00a</td><td>49.00a</td><td>48.00a</td><td>0.70</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>40.50a</td><td>40.50a</td><td>42.50a</td><td>41.17</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.70</td><td>0.70</td><td>0.70</td><td></td><td></td>
          </tr>
          <tr>
            <td rowspan="4">72 h</td><td>Dry</td>
            <td>35.00b</td><td>36.00b</td><td>38.00a</td><td>36.33b</td><td>0.80</td>
            <td rowspan="4">&lt;0.001</td><td rowspan="4">&lt;0.001</td><td rowspan="4">0.063</td>
          </tr>
          <tr>
            <td>Wet</td>
            <td>50.00a</td><td>49.00a</td><td>51.00a</td><td>50.00a</td><td>0.80</td>
          </tr>
          <tr>
            <td>Mean</td>
            <td>42.50a</td><td>42.50a</td><td>44.50a</td><td>43.17</td><td></td>
          </tr>
          <tr>
            <td>SEM</td>
            <td>0.80</td><td>0.80</td><td>0.80</td><td></td><td></td>
          </tr>
        </tbody>
      </table>
    </table-wrap>
  </body>
</article>
"""


class TestJatsRowspanAndSummaryRows(unittest.TestCase):
    def test_headers_and_rows_align_across_rowspan_and_colspan(self) -> None:
        tables = extract_jats_tables(_ROWSPAN_JATS.encode("utf-8"), "PMC13877067.xml", "c" * 64)
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(
            table.headers,
            (
                "Parameters",
                "Season",
                "Morphology / Twigs",
                "Morphology / Branches",
                "Morphology / Barks",
                "Overall Mean",
                "SEM",
                "P-value / M",
                "P-value / S",
                "P-value / M \u00d7 S",
            ),
        )
        self.assertEqual(
            table.rows[0],
            (
                "3 h",
                "Dry",
                "7.40b",
                "7.40b",
                "8.40b",
                "7.73b",
                "0.21",
                "0.296",
                "<0.001",
                "0.036",
            ),
        )
        # Rowspan cells from 3 h and the P-value columns carry into the Wet/Mean/SEM rows.
        self.assertEqual(
            table.rows[1],
            (
                "3 h",
                "Wet",
                "12.00a",
                "11.00a",
                "11.00a",
                "11.33a",
                "0.21",
                "0.296",
                "<0.001",
                "0.036",
            ),
        )
        self.assertEqual(
            table.rows[3],
            ("3 h", "SEM", "0.25", "0.25", "0.25", "", "", "0.296", "<0.001", "0.036"),
        )
        self.assertEqual(len(table.rows), 28)

    def test_pooled_sem_and_mean_rows_are_filtered_from_duplicate_scan(self) -> None:
        tables = extract_jats_tables(_ROWSPAN_JATS.encode("utf-8"), "PMC13877067.xml", "c" * 64)
        table = tables[0]
        # Factor columns hold only pooled SEM numbers (and lettered data cells that are
        # not strict decimals); summary rows are skipped so no numeric series remains.
        for col_idx in (2, 3, 4):
            self.assertEqual(extract_numeric_column(table, col_idx), ())
        self.assertEqual(detect_duplicate_blocks(tables), [])

    def test_is_summary_label_and_row_detection(self) -> None:
        for label in ("SEM", "s.e.m.", "Pooled SEM", "SE", "SD", "Mean", "Mean \u00b1 SD", "P-value", "Total"):
            self.assertTrue(is_summary_label(label), msg=label)
        for label in ("Age (years)", "Mean arterial pressure", "Control", "Taste disturbance", "SEM of score"):
            self.assertFalse(is_summary_label(label), msg=label)
        self.assertTrue(is_summary_row(("3 h", "SEM", "0.25", "0.25")))
        self.assertTrue(is_summary_row(("3 h", "Mean", "9.53", "11.33a")))
        self.assertFalse(is_summary_row(("3 h", "Dry", "7.40b", "7.73b")))

    def test_grim_triple_extraction_skips_summary_rows(self) -> None:
        table = PaperTable(
            table_id="Table 4",
            source_file="PMC1.xml",
            source_sha256="d" * 64,
            headers=("Time point", "Conventional group(N = 21)", "Robustness check"),
            rows=(
                ("2 weeks", "2.48 (1.52)", "ok"),
                ("SEM", "0.25 (0.01)", "pooled"),
                ("Mean", "0.25 (0.01)", "pooled"),
            ),
        )
        triples = extract_table_grim_triples(table)
        self.assertEqual(
            triples,
            [
                {
                    "mean": "2.48",
                    "sd": "1.52",
                    "n": 21,
                    "location": "Table 4:Conventional group(N = 21):row1",
                }
            ],
        )
        self.assertIsNone(check_grim("2.48", 21, location="loc", n_explicit=True))
        # The skipped SEM mean 0.25 would have been GRIM-impossible for n=21.
        self.assertIsNotNone(check_grim("0.25", 21, location="loc", n_explicit=True))


if __name__ == "__main__":
    unittest.main()
