"""Comprehensive test suite for Growth Support, WHO Screening, Safe Foods & Referrals (PDF Section 10)."""

from datetime import date, timedelta
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import config
import db
import nutripal
import setup_db
import app as nutricare_app
from routes import admin as admin_routes
from services.food_suggestion_service import filter_safe_foods
from services.growth_screening_service import screen_child_growth
from services.referral_service import evaluate_referral_recommendation
from services.who_standards import DAYS_PER_MONTH, clear_standards_cache, compute_who_indicators


class GrowthSupportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.test_db = Path(self.tmp_dir.name) / "test_gs.db"
        shutil.copy2(config.DATABASE, self.test_db)

        self._orig_config_db = config.DATABASE
        config.DATABASE = self.test_db

        nutripal.reset_rate_limiter()
        admin_routes.reset_admin_throttle()
        clear_standards_cache()

        nutricare_app.app.config["TESTING"] = True
        self.client = nutricare_app.app.test_client()

        with db.get_connection() as conn:
            self.catalog = [dict(r) for r in conn.execute("SELECT * FROM food_catalog").fetchall()]
            self.rules = [dict(r) for r in conn.execute("SELECT * FROM food_safety_rules WHERE active = 1").fetchall()]

    def tearDown(self):
        clear_standards_cache()
        nutripal.reset_rate_limiter()
        admin_routes.reset_admin_throttle()
        config.DATABASE = self._orig_config_db
        self.tmp_dir.cleanup()

    def _get_csrf(self, path="/growth-support"):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200)
        with self.client.session_transaction() as sess:
            return sess["_csrf_token"]

    def test_existing_records_intact_after_migration(self):
        setup_db.ensure_database_seeded()
        with db.get_connection() as conn:
            children = conn.execute("SELECT id, name, age, gender FROM children ORDER BY id").fetchall()
            growth_count = conn.execute("SELECT COUNT(*) FROM growth_records").fetchone()[0]
        names_by_id = {c["id"]: (c["name"], c["age"], c["gender"]) for c in children}
        self.assertEqual(names_by_id.get(1), ("max", 67, "Female"))
        self.assertGreaterEqual(len(children), 1)
        self.assertGreaterEqual(growth_count, 0)

    def test_safe_food_age_bands_allergies_diet_medical_and_choking_rules(self):
        # 1. Child is 4 months old -> NO complementary food, recipe, or snack suggestions
        res_4m = filter_safe_foods(
            age_months=4.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="non_vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertEqual(res_4m["mode"], "exclusive_breastfeeding_only")
        self.assertEqual(res_4m["eligible_foods"], [])

        # 2. Child is 7 months old -> only 6-8m reviewed entries, honey excluded
        res_7m = filter_safe_foods(
            age_months=7.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="non_vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertGreater(len(res_7m["eligible_foods"]), 0)
        for item in res_7m["eligible_foods"]:
            self.assertLessEqual(item["age_min_months"], 7)
            self.assertGreaterEqual(item["age_max_months"], 7)
            self.assertEqual(item["active"], 1)
            self.assertNotIn("honey", item["name"].lower())

        # 3. Child is 10 months old -> age-appropriate options + choking notes visible
        res_10m = filter_safe_foods(
            age_months=10.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="non_vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertTrue(any(f["name"] == "Whole Wheat Dalia & Softened Roti Pieces" for f in res_10m["eligible_foods"]))
        self.assertTrue(any(f["choking_notes"] for f in res_10m["eligible_foods"]))

        # 4. Child is 18 months old -> 12-23m options appear, infant-only (6-8m) excluded
        res_18m = filter_safe_foods(
            age_months=18.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="non_vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        names_18 = {f["name"] for f in res_18m["eligible_foods"]}
        self.assertIn("Boiled Pasteurised Milk (12+ Months Family Cup)", names_18)
        self.assertNotIn("Soft Rice Mash (Kanji / Dal-Chawal Base)", names_18)

        # 5. Known egg allergy -> egg-tagged items excluded completely
        res_egg = filter_safe_foods(
            age_months=18.0,
            allergy_status="has_allergies",
            known_allergens=["egg"],
            dietary_pattern="non_vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertTrue(all("egg" not in (f["allergen_tags"] or "") for f in res_egg["eligible_foods"]))
        self.assertTrue(any("egg" in ex["reason"].lower() for ex in res_egg["excluded_foods"]))

        # 6. Unknown allergy status -> NOT treated as 'no allergies'; shows explicit caution
        res_unk = filter_safe_foods(
            age_months=18.0,
            allergy_status="unknown",
            known_allergens=[],
            dietary_pattern="non_vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertTrue(any("unknown" in c.lower() for c in res_unk["cautions"]))

        # 7. Vegetarian preference -> excludes meat/fish/egg items
        res_veg = filter_safe_foods(
            age_months=18.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertTrue(all(f["vegetarian_flag"] == "vegetarian" for f in res_veg["eligible_foods"]))

        # 8. Feeding/swallowing concern -> personal suggestions withheld + medical route
        res_swal = filter_safe_foods(
            age_months=18.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="yes",
            medical_red_flags="",
            catalog_rows=self.catalog,
            safety_rules=self.rules,
        )
        self.assertEqual(res_swal["mode"], "medical_review_required")
        self.assertEqual(res_swal["eligible_foods"], [])

        # 9. Honey under 12m & choking foods injected directly -> rejected cleanly
        poisoned_catalog = list(self.catalog) + [
            {
                "id": 9901,
                "name": "Warm Porridge with Honey",
                "local_names": "",
                "food_group": "Cereals & Millets",
                "age_min_months": 6,
                "age_max_months": 24,
                "texture_guidance": "Smooth",
                "preparation": "Mix with raw honey",
                "nutritional_role": "Test",
                "allergen_tags": "",
                "choking_notes": "",
                "safety_precautions": "",
                "vegetarian_flag": "vegetarian",
                "local_availability_tags": "",
                "affordable_alternatives": "",
                "meal_example_title": "",
                "icon_key": "grains",
                "source_url": "",
                "reviewed_by": "Tester",
                "reviewed_at": "2026-12-12",
                "active": 1,
            },
            {
                "id": 9902,
                "name": "Whole Nut Snack",
                "local_names": "",
                "food_group": "Nuts, Seeds & Fats",
                "age_min_months": 12,
                "age_max_months": 59,
                "texture_guidance": "Crunchy",
                "preparation": "Serve whole nut pieces",
                "nutritional_role": "Test",
                "allergen_tags": "peanut",
                "choking_notes": "",
                "safety_precautions": "",
                "vegetarian_flag": "vegetarian",
                "local_availability_tags": "",
                "affordable_alternatives": "",
                "meal_example_title": "",
                "icon_key": "seeds",
                "source_url": "",
                "reviewed_by": "Tester",
                "reviewed_at": "2026-12-12",
                "active": 1,
            },
        ]
        res_safety_gate = filter_safe_foods(
            age_months=10.0,
            allergy_status="none_known",
            known_allergens=[],
            dietary_pattern="vegetarian",
            excluded_foods="",
            local_unavailable_foods="",
            feeding_or_swallowing_concerns="no",
            medical_red_flags="",
            catalog_rows=poisoned_catalog,
            safety_rules=self.rules,
        )
        safe_names = {f["name"] for f in res_safety_gate["eligible_foods"]}
        self.assertNotIn("Warm Porridge with Honey", safe_names)
        self.assertNotIn("Whole Nut Snack", safe_names)

    def test_who_standards_worked_vectors_age_bounds_and_missing_reference_failsafe(self):
        # Verified WHO reference worked vectors
        dob1 = (date(2026, 12, 1) - timedelta(days=1522)).isoformat()
        w1 = compute_who_indicators(
            sex="Female",
            dob_str=dob1,
            measurement_date_str="2026-12-01",
            weight_kg=17.0,
            lenhei_cm=102.0,
            measure_method="standing_height",
        )
        self.assertEqual(w1["waz"], 0.24)

        dob2 = (date(2026, 12, 1) - timedelta(days=44)).isoformat()
        w2 = compute_who_indicators(
            sex="Male",
            dob_str=dob2,
            measurement_date_str="2026-12-01",
            weight_kg=4.0,
            lenhei_cm=50.0,
            measure_method="recumbent_length",
        )
        self.assertEqual(w2["haz"], -3.29)

        # Child older than 59 months (exact 60 months or 67m #1 max) -> under-5 standards withheld
        w_60m = compute_who_indicators(
            sex="Male",
            dob_str="2021-12-01",
            measurement_date_str="2026-12-01",
            weight_kg=20.0,
            lenhei_cm=110.0,
            measure_method="standing_height",
        )
        self.assertEqual(w_60m["status"], "outside_under5_scope")
        self.assertIsNone(w_60m["waz"])
        self.assertIsNone(w_60m["haz"])
        self.assertIsNone(w_60m["whz"])

        screen_older = screen_child_growth(
            {"id": 99, "name": "Older Demo", "age": 67, "gender": "Female", "date_of_birth": "2021-05-01"},
            [{"id": 1, "measurement_date": "2026-12-01", "height": 115.0, "weight": 20.0, "measure_method": "standing_height", "muac_cm": 11.0, "oedema_status": "no"}],
        )
        self.assertTrue(screen_older["outside_under5_scope"])
        self.assertFalse(screen_older["muac_screen"]["applicable"])

        # No valid growth reference configured -> NO z-score fabricated
        w_missing = compute_who_indicators(
            sex="Male",
            dob_str=dob2,
            measurement_date_str="2026-12-01",
            weight_kg=4.0,
            lenhei_cm=50.0,
            measure_method="recumbent_length",
            standards_dir=Path(self.tmp_dir.name) / "missing_who_dir",
        )
        self.assertEqual(w_missing["status"], "reference_unavailable")
        self.assertIsNone(w_missing["waz"])

        # Missing referral rule version -> fail safe
        fail_ref = evaluate_referral_recommendation({"screening_status": "Needs health-worker review"}, rule_version="")
        self.assertTrue(fail_ref["fail_safe"])
        self.assertEqual(fail_ref["priority"], "Manual health-worker review required")

    def test_growth_support_routes_end_to_end_and_privacy(self):
        # 1. Public Overview, Safe Food Library, Age Guidance routes work cleanly
        for url in [
            "/growth-support",
            "/growth-support/safe-foods",
            "/growth-support/safe-foods?age_band=0-5",
            "/growth-support/safe-foods?age_band=12-23&diet=vegetarian&exclude_allergen=dairy",
            "/growth-support/age-guidance",
            "/growth-support/child/1",
            "/growth-support/child/1/handout",
        ]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, f"GET {url} failed with {r.status_code}")

        # 0-5 months public filter hides ALL complementary foods
        r_inf = self.client.get("/growth-support/safe-foods?age_band=0-5")
        self.assertNotIn(b"food-card", r_inf.data)

        # Create a 24-month test child with DOB + severe MUAC measurement -> urgent Panel A + NRC referral
        token = self._get_csrf("/children")
        self.client.post(
            "/children",
            data={
                "csrf_token": token,
                "name": "Demo Under5",
                "age": "24",
                "date_of_birth": "2024-12-01",
                "gender": "Female",
                "guardian": "Asha Demo",
            },
            follow_redirects=True,
        )
        with db.get_connection() as conn:
            new_child = conn.execute("SELECT id FROM children WHERE name = 'Demo Under5'").fetchone()
        cid = new_child["id"]

        # Record measurement with MUAC 11.0 cm (< 11.5 cm) and low weight/height
        m_resp = self.client.post(
            f"/growth-support/child/{cid}/measurements",
            data={
                "csrf_token": token,
                "measurement_date": "2026-12-01",
                "weight": "7.2",
                "height": "80.0",
                "measure_method": "standing_height",
                "muac_cm": "11.0",
                "oedema_status": "no",
                "recorded_by": "Sunita AWW",
                "recorder_role": "Anganwadi Worker (AWW)",
                "measurement_notes": "Follow-up visit",
            },
            follow_redirects=True,
        )
        self.assertEqual(m_resp.status_code, 200)
        self.assertIn(b"Potential severe concern", m_resp.data)
        self.assertIn(b"Arrange Health-Worker / Medical Review", m_resp.data)
        self.assertIn(b"IN-SAM-WHZ-MUAC", m_resp.data)

        # Save egg allergy -> egg excluded on both workspace and printable caregiver handout
        self.client.post(
            f"/growth-support/child/{cid}/food-profile",
            data={
                "csrf_token": token,
                "allergy_status": "has_allergies",
                "known_allergens": ["egg"],
                "dietary_pattern": "non_vegetarian",
                "feeding_or_swallowing_concerns": "no",
                "updated_by": "Sunita AWW",
            },
            follow_redirects=True,
        )
        handout = self.client.get(f"/growth-support/child/{cid}/handout")
        self.assertEqual(handout.status_code, 200)
        self.assertNotIn(b"Well-Cooked Egg", handout.data)
        self.assertIn(b"Arrange Health-Worker / Medical Review First", handout.data)

        # Save Health Worker Review + Referral + Follow-up update
        rev_r = self.client.post(
            f"/growth-support/child/{cid}/reviews",
            data={
                "csrf_token": token,
                "reviewer_name": "Dr. Kavita",
                "reviewer_role": "Medical Officer / Paediatrician",
                "referral_needed": "1",
                "review_notes": "Referred for NRC/PHC assessment",
            },
            follow_redirects=True,
        )
        self.assertEqual(rev_r.status_code, 200)
        self.assertIn(b"Dr. Kavita", rev_r.data)

        ref_r = self.client.post(
            f"/growth-support/child/{cid}/referrals",
            data={
                "csrf_token": token,
                "referral_reason": "MUAC < 11.5 cm & WLZ < -3 SD",
                "referred_to": "District Hospital NRC",
                "facility_type": "Nutrition Rehabilitation Centre (NRC)",
                "priority_level": "Urgent Medical Assessment",
                "rule_code": "IN-SAM-WHZ-MUAC",
                "referral_date": "2026-12-10",
                "follow_up_date": "2026-12-01",
                "created_by": "Sunita AWW",
                "reviewer_role": "Anganwadi Worker (AWW)",
                "next_action": "Ensure caregiver visit to NRC",
            },
            follow_redirects=True,
        )
        self.assertEqual(ref_r.status_code, 200)
        self.assertIn(b"District Hospital NRC", ref_r.data)

        # Verify overview dashboard counts reflect open + overdue referral cleanly
        ov = self.client.get("/growth-support?status=overdue")
        self.assertEqual(ov.status_code, 200)
        self.assertIn(b"Demo Under5", ov.data)

        # Update referral status
        with db.get_connection() as conn:
            ref_row = conn.execute("SELECT id FROM referrals WHERE child_id = ?", (cid,)).fetchone()
        upd_r = self.client.post(
            f"/growth-support/referrals/{ref_row['id']}/update",
            data={
                "csrf_token": token,
                "status": "Assessed at Facility",
                "follow_up_date": "2026-12-20",
                "outcome_note": "Assessed at PHC/NRC",
                "next_action": "Home follow-up visit",
            },
            follow_redirects=True,
        )
        self.assertEqual(upd_r.status_code, 200)
        self.assertIn(b"Assessed at Facility", upd_r.data)

        # Privacy boundary: NutriPal mock call must NEVER receive Demo Under5 / DOB / measurements
        captured = []

        class _FakeResp:
            text = "Soft mashed ragi and moong dal are safe educational examples for toddlers."

        class _FakeModels:
            def generate_content(self, model, contents, config):
                captured.append(contents)
                return _FakeResp()

        class _FakeClient:
            def __init__(self, api_key, http_options=None):
                self.models = _FakeModels()

        class _FakeGenAI:
            Client = _FakeClient

        orig_key, orig_genai = nutripal.GEMINI_API_KEY, nutripal.genai
        try:
            nutripal.GEMINI_API_KEY = "test-only-dummy"
            nutripal.genai = _FakeGenAI
            ai_r = self.client.post(
                "/ask-nutripal",
                json={"question": "What textures help a 9 month old eat soft ragi safely?"},
                headers={"X-CSRFToken": token},
            )
            self.assertEqual(ai_r.status_code, 200)
            self.assertEqual(len(captured), 1)
            sent_low = captured[0].lower()
            self.assertNotIn("demo under5", sent_low)
            self.assertNotIn("2024-12-01", sent_low)
            self.assertNotIn("sunita aww", sent_low)
        finally:
            nutripal.GEMINI_API_KEY, nutripal.genai = orig_key, orig_genai


if __name__ == "__main__":
    unittest.main()
