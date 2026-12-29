"""Synthetic DB and probe observations for the Station reset checks."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

from fixtures import expected
from station import API, MIGRATIONS, OTHER, SEEDED, exercise


class StationLab:
    root = Path(__file__).resolve().parents[2]

    def __init__(self):
        self.migrations = deepcopy(MIGRATIONS)
        self.seeded = set()
        self.rows = expected("station")
        self.api = API.copy()
        self.changed = False
        self.duplicate = False
        self.stale = False
        self.fail_city = None

    def exec(self, service, *args, stdin=None):
        if service == "probe":
            return "\n".join(self.api)
        if service == "redis":
            assert args[-1] == "NX"
            return "OK"
        assert service == "db"
        if "to_regclass" in stdin:
            return "t"
        if "flyway_schema_history" in stdin:
            return json.dumps(self.migrations)
        if "INSERT INTO" in stdin:
            tenant, = (item[7:] for item in args if item.startswith("tenant="))
            if tenant == self.fail_city:
                raise ConnectionError("seed unavailable")
            self.seeded.add(tenant)
            return ""
        if "UPDATE r001_station" in stdin:
            self.changed = True
            self.rows[0][2] = 1
            return "001-0193d4e7-1da0-7fa4-a501-f4c7b1632001"
        tenant = "001" if "r001_station" in stdin else "002"
        if "count(*)" in stdin:
            counts = [int(tenant in self.seeded)] * len(SEEDED) + [0] * len(OTHER)
            if self.stale:
                counts[-1] = 1
            if self.duplicate and tenant in self.seeded:
                counts[0] += 1
            return json.dumps(counts)
        return json.dumps(self.rows[int(tenant) - 1])


class StationReset(unittest.TestCase):
    def test_three_fresh_generations_restore_both_regions(self):
        for index in range(4):
            report = exercise(StationLab(), index)
            self.assertEqual(report["baseline"], [["001", "시청 시험소", 4], ["002", "둔산 시험소", 2]])
            self.assertEqual(report["changed"], None if index == 3 else
                             [["001", "시청 시험소", 1], ["002", "둔산 시험소", 2]])
            self.assertEqual(len(report["api"]), 6)

    def test_old_rows_stop_seed_even_outside_the_fixture_tables(self):
        lab = StationLab()
        lab.stale = True
        with self.assertRaisesRegex(ValueError, "행 수"):
            exercise(lab, 0)
        self.assertFalse(lab.seeded)

    def test_duplicate_region_fails_before_inventory_change(self):
        lab = StationLab()
        lab.duplicate = True
        with self.assertRaisesRegex(ValueError, "행 수"):
            exercise(lab, 0)
        self.assertFalse(lab.changed)

    def test_wrong_owner_missing_join_or_unrestored_stock(self):
        for row in (["002", "시청 시험소", 4], None, ["001", "시청 시험소", 1]):
            lab = StationLab()
            lab.rows[0] = row
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "fixture mismatch"):
                exercise(lab, 3)

    def test_migration_failure_or_wrong_version_blocks_seed(self):
        for pos, value in ((0, "202612230931"), (1, "unexpected.sql"), (2, False)):
            lab = StationLab()
            lab.migrations[2][pos] = value
            with self.subTest(pos=pos), self.assertRaisesRegex(ValueError, "Flyway"):
                exercise(lab, 0)
            self.assertFalse(lab.seeded)

    def test_partial_seed_requires_fresh_generation(self):
        lab = StationLab()
        lab.fail_city = "002"
        with self.assertRaises(ConnectionError):
            exercise(lab, 0)
        self.assertEqual(lab.seeded, {"001"})
        with self.assertRaisesRegex(ValueError, "행 수"):
            exercise(lab, 0)
        self.assertEqual(exercise(StationLab(), 0)["baseline"], expected("station"))

    def test_missing_or_repeated_probe_result(self):
        for api in ([], API[:-1], API[:3] * 2):
            lab = StationLab()
            lab.api = api
            with self.subTest(api=api), self.assertRaisesRegex(ValueError, "조회 증빙"):
                exercise(lab, 1)
