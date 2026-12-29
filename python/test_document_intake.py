import unittest

import document_intake


class DocumentIntakeTests(unittest.TestCase):
    def test_supplier_invoice_extracts_inbound_supplier_items_and_total(self):
        result = document_intake.classify_document(
            """            TAX INVOICE
            Supplier Name: Fresh Grain Co
SKU-RICE Basmati rice 5 bori 1200.00 6000.00
Grand Total: 6000.00"""
        )

        self.assertEqual(result["direction"], "IN")
        self.assertEqual(result["event_type"], "BILL_CAPTURED")
        self.assertEqual(result["supplier_name"], "Fresh Grain Co")
        self.assertEqual(result["items"][0]["sku_code"], "SKU-RICE")
        self.assertEqual(result["items"][0]["name"], "Basmati rice")
        self.assertEqual(result["items"][0]["quantity"], 5)
        self.assertEqual(result["items"][0]["unit_cost"], 1200)
        self.assertEqual(result["total_amount"], 6000)

    def test_customer_delivery_challan_is_outbound(self):
        result = document_intake.classify_document(
            """            DELIVERY CHALLAN
            Customer Name: North Market Shop
Basmati rice 3 bori 1200.00 3600.00"""
        )

        self.assertEqual(result["direction"], "OUT")
        self.assertEqual(result["event_type"], "TRUCK_DISPATCHED")
        self.assertEqual(result["customer_name"], "North Market Shop")
        self.assertIsNone(result["items"][0]["sku_code"])
        self.assertEqual(result["items"][0]["name"], "Basmati rice")
        self.assertEqual(result["items"][0]["quantity"], 3)

    def test_short_ocr_text_is_rejected(self):
        with self.assertRaises(ValueError):
            document_intake.classify_document("IN")

    def test_known_supplier_and_matching_purchase_rate_raise_inbound_confidence(self):
        result = document_intake.classify_document(
            """PURCHASE INVOICE
Supplier Name: Ramesh Traders
SKU-RICE Basmati rice 20 peti 1200 24000""",
            known_suppliers=[{"name": "Ramesh Traders", "phone": "9876543210"}],
            last_purchase_costs={"SKU-RICE": 1200},
        )

        self.assertEqual(result["direction"], "IN")
        self.assertGreaterEqual(result["confidence_score"], 0.8)
        self.assertTrue(result["signals"]["supplier_match"])
        self.assertIn("purchase_rate_matches_history", [
            signal["name"] for signal in result["signals"]["header"]
        ])

    def test_customer_challan_and_selling_rate_identify_outbound(self):
        result = document_intake.classify_document(
            """DELIVERY CHALLAN
Ship To: North Market Shop
SKU-RICE Basmati rice 20 peti 1500 30000""",
            known_customers=[{"name": "North Market Shop"}],
            last_purchase_costs={"SKU-RICE": 1200},
        )

        self.assertEqual(result["direction"], "OUT")
        self.assertGreaterEqual(result["confidence_score"], 0.8)
        self.assertTrue(result["signals"]["customer_match"])
        self.assertEqual(result["event_type"], "TRUCK_DISPATCHED")

    def test_generic_tax_invoice_is_ambiguous_without_direction_evidence(self):
        result = document_intake.classify_document("TAX INVOICE\nStore copy")

        self.assertEqual(result["direction"], "AMBIGUOUS")
        self.assertLess(result["confidence_score"], 0.8)


if __name__ == "__main__":
    unittest.main()
