"""사이클 9 수정 검증: C8-1/C8-2/C7-1/C7-2/C6-2.

실행: python3 -m unittest marketplace.test_margin_gate
또는: python3 marketplace/test_margin_gate.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from marketplace.product_selection import (  # noqa: E402
    check_margin_gate,
    load_rules,
    lowest_unit_price_basis,
    max_supply_price,
    score_candidate,
)
from marketplace.market_research import judge_market, research_defaults  # noqa: E402

RULES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "selection_rules.yaml")


class TestGateShipping(unittest.TestCase):
    """C8-2: 배송비가 마진에서 빠진다."""

    def test_shipping_reduces_margin(self):
        no_ship = check_margin_gate(9350, 3785, 0.08, 15.0, 1500)
        with_ship = check_margin_gate(9350, 3785, 0.08, 15.0, 1500,
                                      shipping_krw=4000)
        self.assertTrue(no_ship["ok"])
        self.assertEqual(no_ship["margin_krw"] - with_ship["margin_krw"], 4000)
        self.assertFalse(with_ship["ok"])  # 콜라비급 저단가는 배송비로 탈락

    def test_default_unchanged(self):
        gate = check_margin_gate(17900, 7400, 0.108, 15.0, 1500)
        self.assertEqual(gate["shipping_krw"], 0)
        self.assertTrue(gate["ok"])


class TestMaxSupplyAndUnitPrice(unittest.TestCase):
    """C8-1: 상한은 최저 단위가격 기준, 두 바닥 중 낮은 쪽."""

    def test_krw_floor_binds_low_price(self):
        # 콜라비 토스 9,350원: 마진율 바닥 7,199원 vs 순익 바닥 7,102원
        self.assertEqual(max_supply_price(9350, 0.08, 15.0, 1500), 7102)

    def test_lowest_unit_price_conversion(self):
        listings = [
            {"channel": "toss", "price_krw": 11080, "weight_kg": 2},
            {"channel": "toss", "price_krw": 10410, "weight_kg": 3},
        ]
        basis = lowest_unit_price_basis(listings, 2)
        self.assertEqual(basis["converted_price_krw"], 6940)
        # 홍가리비 상한: 대표값 기준 8,531원이 아니라 4,885원
        self.assertEqual(
            max_supply_price(basis["converted_price_krw"], 0.08, 15.0, 1500),
            4885)


class TestSourceExclusion(unittest.TestCase):
    """C7-1/C7-2: 출처를 남기고, 출처로 제외한다."""

    def _candidate(self, source, brand=""):
        return {"pd_no": "1", "name": "테스트 상품", "brand": brand,
                "source": source, "site_category": "", "bucket": "",
                "price_krw": 3000, "sold_out": False, "rating": 4.5,
                "review_count": 100, "url": "", "image_url": ""}

    def test_daisomall_source_excluded_even_other_brand(self):
        rules = load_rules(RULES_PATH)
        result = score_candidate(
            self._candidate("daisomall", brand="다른브랜드"),
            {"shopify_score": 80, "grade": "A"}, 2000,
            "supplier_prices.csv", rules)
        self.assertIn("제외 출처", result["excluded_reason"])

    def test_output_keeps_brand_and_source(self):
        rules = load_rules(RULES_PATH)
        result = score_candidate(
            self._candidate("fruit-consignment", brand="제주농가"),
            {"shopify_score": 80, "grade": "A"}, 2000,
            "supplier_prices.csv", rules)
        self.assertEqual(result["brand"], "제주농가")
        self.assertEqual(result["source"], "fruit-consignment")
        self.assertEqual(result["excluded_reason"], "")


class TestUnknownCompetitionNeverList(unittest.TestCase):
    """C6-2: 경쟁 unknown·모의 공급가에서는 LIST가 나오지 않는다."""

    def _item(self, source, provisional):
        return {"name": "테스트", "grade": "A", "shopify_score": 80,
                "sale_price_coupang": 20000,
                "margin_coupang": {"margin_pct": 45.0, "margin_krw": 9000},
                "supply_price": 9000, "supply_price_source": source,
                "provisional_supply_price": provisional}

    def test_unknown_competition_is_review(self):
        rules = load_rules(RULES_PATH)
        cfg = research_defaults(rules)
        self.assertTrue(cfg["require_competitor_data"])
        judged = judge_market(
            self._item("supplier_prices.csv", False), "coupang", rules, cfg,
            {"status": "unknown"},
            {"status": "unknown", "reason": "검색 실패"})
        self.assertEqual(judged["verdict"], "REVIEW")

    def test_mock_supply_never_list_even_with_competitors(self):
        rules = load_rules(RULES_PATH)
        cfg = research_defaults(rules)
        judged = judge_market(
            self._item("mock_supply_prices.csv", False), "coupang", rules,
            cfg, {"status": "unknown"},
            {"status": "ok", "count": 3, "price_min": 21000,
             "price_median": 22000, "top_review_count": 10})
        self.assertEqual(judged["verdict"], "REVIEW")


if __name__ == "__main__":
    unittest.main()
