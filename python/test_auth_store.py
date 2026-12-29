import os
import tempfile
import unittest

import auth_store


class AuthStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "auth.sqlite3")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_password_hash_and_signed_access_token(self):
        user = auth_store.create_user(
            email="owner@example.test",
            password="secure-test-password",
            database_path=self.database_path,
        )
        stored_user = auth_store.find_user_by_id(user["user_id"], self.database_path)
        tokens = auth_store.issue_tokens(stored_user, self.database_path)

        self.assertTrue(auth_store.verify_password("secure-test-password", stored_user["password_hash"]))
        self.assertFalse(auth_store.verify_password("wrong-password", stored_user["password_hash"]))
        self.assertEqual(
            auth_store.verify_access_token(tokens["access_token"], self.database_path)["user_id"],
            user["user_id"],
        )
        self.assertIsNone(
            auth_store.verify_access_token(tokens["access_token"] + "bad", self.database_path)
        )

    def test_invited_worker_sets_password_and_refresh_token_rotates(self):
        owner = auth_store.create_user(
            email="owner@example.test",
            password="secure-owner-password",
            database_path=self.database_path,
        )
        profile = auth_store.save_profile(
            owner["user_id"],
            {
                "business_name": "Test Shop",
                "business_category": "KIRANA_GROCERY",
                "business_type": "RETAILER",
                "business_size": "SMALL",
                "team_size_bucket": "JUST_ME",
            },
            self.database_path,
        )
        invited = auth_store.create_user(
            email="worker@example.test",
            role="WORKER",
            business_id=profile["business_id"],
            database_path=self.database_path,
        )
        self.assertFalse(auth_store.verify_password(
            "secure-worker-password",
            auth_store.find_user_by_email(invited["email"], self.database_path)["password_hash"],
        ))
        auth_store.activate_invited_worker(
            invited["email"],
            "Worker One",
            "secure-worker-password",
            database_path=self.database_path,
        )
        worker = auth_store.find_user_by_email(invited["email"], self.database_path)
        self.assertTrue(auth_store.verify_password("secure-worker-password", worker["password_hash"]))
        self.assertEqual(worker["role"], "WORKER")
        self.assertEqual(worker["business_id"], profile["business_id"])

        original = auth_store.issue_tokens(worker, self.database_path)
        rotated = auth_store.rotate_refresh_token(
            original["refresh_token"], self.database_path
        )
        self.assertIsNotNone(rotated)
        self.assertIsNone(
            auth_store.rotate_refresh_token(
                original["refresh_token"], self.database_path
            )
        )
        self.assertIsNotNone(
            auth_store.verify_refresh_token(
                rotated["refresh_token"], self.database_path
            )
        )

    def test_onboarding_profile_is_saved_and_linked_to_owner(self):
        user = auth_store.create_user(
            phone="+919876543210",
            database_path=self.database_path,
        )
        profile = auth_store.save_profile(
            user["user_id"],
            {
                "business_name": "Test Shop",
                "business_category": "KIRANA_GROCERY",
                "business_type": "RETAILER",
                "business_size": "SMALL",
                "team_size_bucket": "JUST_ME",
            },
            self.database_path,
        )

        updated_user = auth_store.find_user_by_id(user["user_id"], self.database_path)
        self.assertEqual(updated_user["business_id"], profile["business_id"])
        self.assertEqual(
            auth_store.get_profile(profile["business_id"], self.database_path)["business_category"],
            "KIRANA_GROCERY",
        )

    def test_owner_can_save_business_coordinates_without_profile_replacement_losing_them(self):
        user = auth_store.create_user(
            email="location-owner@example.test",
            password="secure-location-password",
            database_path=self.database_path,
        )
        profile_data = {
            "business_name": "Location Shop",
            "business_category": "KIRANA_GROCERY",
            "business_type": "RETAILER",
            "business_size": "SMALL",
            "team_size_bucket": "JUST_ME",
        }
        profile = auth_store.save_profile(user["user_id"], profile_data, self.database_path)
        auth_store.update_business_location(
            profile["business_id"],
            latitude=26.9124,
            longitude=75.7873,
            location_label="Jaipur",
            database_path=self.database_path,
        )

        updated_profile = auth_store.save_profile(
            user["user_id"],
            profile_data,
            self.database_path,
        )

        self.assertEqual(updated_profile["latitude"], 26.9124)
        self.assertEqual(updated_profile["longitude"], 75.7873)
        self.assertEqual(updated_profile["location_label"], "Jaipur")


if __name__ == "__main__":
    unittest.main()
