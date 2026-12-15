"""Check preview geography without a network connection or machine-specific zone."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from allocator import cli, locations, pricing

TABLE = """US\t+404251-0740023\tAmerica/New_York\tEastern
AU\t-3352+15113\tAustralia/Sydney
"""


def report(*zones):
    return {
        "machine": "e2-standard-2",
        "project": "demo",
        "image": "ubuntu",
        "model": "SPOT",
        "seconds": 14400,
        "ranked": [
            {
                "region": zone.rsplit("-", 1)[0],
                "zone": zone,
                "obtainability": 0.9,
                "estimated_spot_seconds": 3600,
                "network": {"create": True},
                "source": "zonal capacity advisor",
            }
            for zone in zones
        ],
        "excluded": {},
    }


class PlacementLocations(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TZ="America/New_York", COLUMNS="120"))
        self.enterContext(patch.object(locations.Path, "read_text", return_value=TABLE))

    def test_zone_city_miles_and_order_are_consistent_across_output_formats(self):
        raw = report("asia-northeast1-a", "us-east4-b", "us-east4-a", "future-east1-a")
        with patch.object(locations.metadata, "read", side_effect=AssertionError):
            result = locations.annotate(raw, worker=False)
        self.assertEqual(
            raw,
            report("asia-northeast1-a", "us-east4-b", "us-east4-a", "future-east1-a"),
        )
        data = json.loads(json.dumps(result))
        self.assertEqual(
            data["distance_origin"], {"city": "New York", "source": "time_zone"}
        )
        rows = data["ranked"]
        self.assertEqual([r["zone"] for r in rows], [r["zone"] for r in raw["ranked"]])
        self.assertEqual(rows[0]["city"], "Tokyo")
        self.assertTrue(6700 < rows[0]["distance_miles"] < 6800)
        self.assertEqual(rows[1]["distance_miles"], 217)
        self.assertEqual(rows[2]["distance_miles"], 217)
        self.assertEqual(rows[3], raw["ranked"][3])
        with redirect_stdout(io.StringIO()) as out:
            cli.show_plan(result)
        self.assertIn("distance from New York (time zone)", out.getvalue())
        self.assertRegex(
            out.getvalue(), r"us-east4-b +Ashburn, VA +~217 mi +· +90% obtainability"
        )
        self.assertIn("01:00:00 forecast", out.getvalue())
        self.assertIn("create temporary NAT", out.getvalue())
        result["usd_per_hour"] = {"us-east4": {"spot": 0.01, "standard": 0.04}}
        table = pricing.table(result)
        self.assertIn("us-east4  Ashburn, VA  ~217 mi", table)
        self.assertIn("75%", table)

    def test_utc_unknown_or_missing_zone_data_still_shows_city(self):
        for zone in ("UTC", "Etc/UTC", "Unknown/Here", ""):
            with self.subTest(zone=zone), patch.dict(os.environ, TZ=zone):
                result = locations.annotate(report("asia-east1-a"), worker=False)
                self.assertNotIn("distance_origin", result)
                self.assertEqual(
                    locations.label(result["ranked"][0]), "Changhua County, Taiwan"
                )
        with patch.object(locations.Path, "read_text", side_effect=FileNotFoundError):
            result = locations.annotate(report("us-east4-b"), worker=False)
            self.assertNotIn("distance_miles", result["ranked"][0])
        self.assertEqual(locations.annotate(report(), worker=False), report())

    def test_worker_uses_its_region_and_handles_missing_metadata(self):
        with patch.object(
            locations.metadata,
            "read",
            return_value=("projects/42/zones/us-west4-b", None),
        ) as read:
            result = locations.annotate(report("us-west4-c", "us-east4-a"), worker=True)
            read.assert_called_once_with("instance/zone")
        self.assertEqual(
            result["distance_origin"], {"city": "Las Vegas, NV", "source": "worker"}
        )
        self.assertEqual(result["ranked"][0]["distance_miles"], 0)
        self.assertIn("~0 mi", locations.label(result["ranked"][0]))
        with patch.object(locations.metadata, "read", side_effect=TimeoutError):
            result = locations.annotate(report("us-east4-a"), worker=True)
            self.assertNotIn("distance_origin", result)

    def test_short_coordinates_and_international_date_line(self):
        _, lat, lon = locations._point("Australia/Sydney", TABLE)
        self.assertAlmostEqual(lat, -33 - 52 / 60)
        self.assertAlmostEqual(lon, 151 + 13 / 60)
        self.assertEqual(locations._miles(("a", 0, 179), ("b", 0, -179)), 138)
        self.assertIsNone(
            locations._point("America/New_York", "US\tbad\tAmerica/New_York")
        )

    def test_narrow_preview_keeps_location_beside_zone(self):
        result = locations.annotate(report("us-east4-a"), worker=False)
        with (
            patch.dict(os.environ, COLUMNS="80"),
            redirect_stdout(io.StringIO()) as out,
        ):
            cli.show_plan(result)
        self.assertIn("us-east4-a  Ashburn, VA  ~217 mi\n      90%", out.getvalue())
