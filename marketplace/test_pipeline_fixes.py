"""심층 점검 P0/P1 수정 회귀 테스트.

실행: python3 -m unittest marketplace.test_pipeline_fixes -v
"""
import ast
import csv
import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation import trending_ai_orchestrator as tao  # noqa: E402
from marketplace import market_research as mr  # noqa: E402
from marketplace import pipeline as pl  # noqa: E402
from marketplace.coupang_client import (  # noqa: E402
    CoupangClient,
    _order_list_path,
    _return_list_path,
)
from marketplace.product_selection import (  # noqa: E402
    _sale_price,
    load_rules,
    score_candidate,
)
from marketplace.supplier import (  # noqa: E402
    ManualSupplier,
    SupplierOrder,
)
from scripts import collect_kr_beauty_sellers as kbs  # noqa: E402

RULES_PATH = str(ROOT / "marketplace" / "selection_rules.yaml")
EMPTY_SELECTION = {
    "selected": [],
    "awaiting_supply_price": [],
    "excluded": [],
    "counts": {"selected": 0, "awaiting_supply_price": 0, "excluded": 0},
}


class TestSecurityAndHardening(unittest.TestCase):
    """P0-1: 평문 자격증명 제거 및 chief_of_staff 보안 보강 검증."""

    SCRUBBED_FILES = (
        "setup_github_secrets.ps1",
        "setup_github_secrets_cli.sh",
        "auto_setup_gemini.bat",
        "archive/broken_scripts_2026-09-04/setup_github_secrets.py.broken",
    )

    def test_no_hardcoded_gemini_key_or_plaintext_email_secret(self):
        gemini_pat = re.compile(r"AIzaSy[A-Za-z0-9_-]{20,}")
        naver_pat = re.compile(r"coar0000@naver\.com")
        for rel in self.SCRUBBED_FILES:
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(gemini_pat.search(text), f"Gemini key pattern found in {rel}")
            self.assertIsNone(naver_pat.search(text), f"Hardcoded email found in {rel}")

    def test_chief_of_staff_no_shell_true_or_stale_repo_url(self):
        text = (ROOT / "chief_of_staff.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                        self.assertIsNot(kw.value.value, True, "shell=True must not be used")
        self.assertNotIn("coar0000-wq/jarvis-luna", text)
        self.assertIn("coarfamily-cyber/jarvis-luna/actions", text)

    LEGACY_GIT_SCRIPTS = (
        "JARVIS_AUTO_FIX_ALL.py",
        "JARVIS_DEEP_DIAGNOSTIC.py",
        "JARVIS_FINAL_FIX.py",
        "deploy.py",
        "fix_jarvis_luna_path.py",
        "jarvis_deep_analysis.py",
        "jarvis_github_diagnose.py",
        "jarvis_github_fix_advanced.py",
        "jarvis_instant_commit.py",
        "push_realtime_data.py",
        "push_to_github.py",
        "run_fix.py",
    )

    def test_legacy_git_scripts_no_shell_true(self):
        """P1: 레거시 Git 스크립트가 shell=True로 명령 문자열을 실행하지 않는다."""
        for rel in self.LEGACY_GIT_SCRIPTS:
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                            self.assertIsNot(kw.value.value, True, f"shell=True must not be used in {rel}")

    def test_render_blueprint_matches_jarvis_luna_runtime(self):
        """P1: render.yaml이 jarvis_luna_complete.py의 실행 방식·환경변수와 맞는다."""
        import yaml

        doc = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
        svc = doc["services"][0]
        script = (ROOT / "jarvis_luna_complete.py").read_text(encoding="utf-8")
        keys = {e["key"] for e in svc["envVars"]}

        # jarvis_luna_complete.py는 포트를 여는 웹 서버가 아니라 1회 실행 후 종료하는 배치다.
        self.assertEqual(svc["type"], "cron")
        self.assertTrue(svc["schedule"])
        self.assertEqual(svc["runtime"], "python")
        self.assertEqual(svc["startCommand"], "python jarvis_luna_complete.py")
        self.assertIn("PYTHON_VERSION", keys)
        self.assertIn("GEMINI_API_KEY", keys)
        self.assertIn("GEMINI_API_KEY", script)
        self.assertNotIn("OPENAI_API_KEY", keys)


class TestCoupangClientSpec(unittest.TestCase):
    """P0-2: 쿠팡 WING HMAC 서명 순서 및 v4 vendorId 경로 검증."""

    def test_hmac_signature_message_order_signed_date_first(self):
        secret = "test-secret"
        method = "GET"
        path = "/v2/providers/openapi/apis/api/v4/vendors/A00123456/ordersheets"
        query = "createdAtFrom=2026-10-01&createdAtTo=2026-10-02"
        signed_date = "261001T090000Z"

        expected_msg = f"{signed_date}{method}{path}{query}".encode("utf-8")
        expected_sig = hmac.new(secret.encode("utf-8"), expected_msg, hashlib.sha256).hexdigest()

        client = CoupangClient(vendor_id="A00123456", access_key="ak", secret_key=secret)
        self.assertEqual(client._signature(method, path, query, signed_date), expected_sig)

    def test_vendor_scoped_v4_paths(self):
        self.assertEqual(
            _order_list_path("A00123456"),
            "/v2/providers/openapi/apis/api/v4/vendors/A00123456/ordersheets",
        )
        self.assertEqual(
            _return_list_path("A00123456"),
            "/v2/providers/openapi/apis/api/v4/vendors/A00123456/returnRequests",
        )

    def test_client_list_orders_uses_vendor_id_path(self):
        client = CoupangClient(vendor_id="A00999999", access_key="ak", secret_key="sk")
        with patch.object(client, "_request", return_value={"data": []}) as req:
            client.list_orders("2026-10-01", "2026-10-02")
        req.assert_called_once()
        method, path = req.call_args[0][0], req.call_args[0][1]
        self.assertEqual(method, "GET")
        self.assertEqual(path, "/v2/providers/openapi/apis/api/v4/vendors/A00999999/ordersheets")


class TestPipelineFixes(unittest.TestCase):
    """P0-3 & P1-1: 다품목 확장, fail-closed, confirm 상태전이, 재고부족, 중복방지."""

    def test_normalize_coupang_orders_expands_multi_item(self):
        raw = {
            "orderId": "20261001001",
            "shipmentBoxId": "998877",
            "receiverName": "홍길동",
            "orderItems": [
                {"vendorItemId": "111", "sellerProductId": "P1", "sellerProductName": "상품A", "shippingCount": 1, "salesPrice": 12000},
                {"vendorItemId": "222", "sellerProductId": "P2", "sellerProductName": "상품B", "shippingCount": 2, "salesPrice": 15000},
            ],
        }
        items = pl.normalize_coupang_orders(raw)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["order_id"], "20261001001-111")
        self.assertEqual(items[1]["order_id"], "20261001001-222")
        self.assertEqual(items[1]["quantity"], 2)

    def test_research_exception_fails_closed_blocking_listings(self):
        selected_one = {
            "selected": [
                {
                    "pd_no": "P-FAIL-CLOSED",
                    "name": "테스트상품",
                    "sale_price_coupang": 18000,
                    "supply_price": 7000,
                    "grade": "A",
                }
            ],
            "awaiting_supply_price": [],
            "excluded": [],
            "counts": {"selected": 1, "awaiting_supply_price": 0, "excluded": 0},
        }
        with tempfile.TemporaryDirectory() as td:
            cfg = pl.PipelineConfig(
                marketplace="coupang",
                confirm=False,
                mock=True,
                skip_research=False,
                out_dir=os.path.join(td, "out"),
                state_path=os.path.join(td, "state.json"),
                rules_path=RULES_PATH,
            )
            with patch.object(pl, "select_products", return_value=selected_one), \
                 patch.object(pl, "research_products", side_effect=RuntimeError("boom")):
                report = pl.run_pipeline(cfg)
            self.assertEqual(report.listed_count, 0)
            self.assertTrue(any("시장 리서치 실패" in e for e in report.errors))
            self.assertTrue(
                any(s["stage"] == "list" and s["status"] == "skipped_research" for s in report.steps)
            )

    def test_confirm_handles_unconfirmed_stock_missing_fee_rate_and_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = os.path.join(td, "out")
            state_path = os.path.join(td, "state.json")
            supply_csv = os.path.join(td, "supply.csv")
            with open(supply_csv, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["pd_no", "supply_price_krw", "supplier_name", "stock_quantity"])
                w.writerow(["P100", "5000", "테스트공급처", ""])

            fake_raw_order = {
                "orderId": "CP-REAL-1",
                "shipmentBoxId": "SB-1",
                "receiverName": "홍길동",
                "receiverContact1": "010-1111-2222",
                "receiverAddress": "서울시 강남구",
                "receiverZipCode": "06000",
                "orderItems": [
                    {
                        "vendorItemId": "V1",
                        "sellerProductId": "P100",
                        "sellerProductName": "테스트상품",
                        "shippingCount": 1,
                        "salesPrice": 15000,
                    }
                ],
            }

            class FakeCoupang:
                def list_orders(self, *_args, **_kwargs):
                    return {"data": [fake_raw_order]}

            cfg = pl.PipelineConfig(
                marketplace="coupang",
                confirm=True,
                mock=False,
                skip_research=True,
                out_dir=out_dir,
                state_path=state_path,
                rules_path=RULES_PATH,
                supply_prices_path=supply_csv,
            )

            with patch.object(pl, "_make_clients", return_value=(FakeCoupang(), None)), \
                 patch.object(pl, "select_products", return_value=EMPTY_SELECTION):
                r1 = pl.run_pipeline(cfg)
                self.assertEqual(r1.errors, [])
                state1 = json.loads(Path(state_path).read_text(encoding="utf-8"))
                self.assertEqual(state1["orders"]["CP-REAL-1"]["status"], "supplier_sent")
                self.assertIsNotNone(state1["orders"]["CP-REAL-1"]["fee_rate"])
                self.assertGreater(state1["orders"]["CP-REAL-1"]["margin_per_unit"], 0)

                # 재실행 시 이미 supplier_sent 상태이므로 중복 건너뛰기
                r2 = pl.run_pipeline(cfg)
                self.assertTrue(
                    any(s["stage"] == "supplier" and s["status"] == "skipped_duplicate" for s in r2.steps)
                )

    def test_short_stock_stops_before_supplier_sheet(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = os.path.join(td, "out")
            state_path = os.path.join(td, "state.json")
            supply_csv = os.path.join(td, "supply.csv")
            with open(supply_csv, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["pd_no", "supply_price_krw", "supplier_name", "stock_quantity"])
                w.writerow(["P200", "5000", "테스트공급처", "1"])

            fake_raw_order = {
                "orderId": "CP-SHORT-1",
                "shipmentBoxId": "SB-2",
                "receiverName": "홍길동",
                "orderItems": [
                    {
                        "vendorItemId": "V2",
                        "sellerProductId": "P200",
                        "sellerProductName": "재고부족상품",
                        "shippingCount": 5,
                        "salesPrice": 15000,
                    }
                ],
            }

            class FakeCoupang:
                def list_orders(self, *_args, **_kwargs):
                    return {"data": [fake_raw_order]}

            cfg = pl.PipelineConfig(
                marketplace="coupang",
                confirm=True,
                mock=False,
                skip_research=True,
                out_dir=out_dir,
                state_path=state_path,
                rules_path=RULES_PATH,
                supply_prices_path=supply_csv,
            )

            with patch.object(pl, "_make_clients", return_value=(FakeCoupang(), None)), \
                 patch.object(pl, "select_products", return_value=EMPTY_SELECTION):
                report = pl.run_pipeline(cfg)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.supplier_sheets, [])
            self.assertTrue(any(s["stage"] == "stock" and s["status"] == "short" for s in report.steps))
            state = json.loads(Path(state_path).read_text(encoding="utf-8"))
            self.assertEqual(state["orders"]["CP-SHORT-1"]["status"], "failed")


class TestSupplierSecurityAndDedup(unittest.TestCase):
    """P1-1: 공급처 CSV 수식 인젝션 방어 및 당일 중복 발주 방지."""

    def test_safe_csv_cell_neutralizes_formula_prefixes(self):
        for payload in ("=CMD|' /C calc'!A0", "+1+1", "-2+3", "@SUM(A1:A2)", "\t=1", "\r=1"):
            safe = ManualSupplier._safe_csv_cell(payload)
            self.assertTrue(safe.startswith("'"), f"Failed to neutralize {payload!r}")
        self.assertEqual(ManualSupplier._safe_csv_cell("홍길동"), "홍길동")
        self.assertEqual(ManualSupplier._safe_csv_cell(12345), 12345)

    def test_manual_supplier_deduplicates_same_day_order(self):
        with tempfile.TemporaryDirectory() as td:
            sup = ManualSupplier(out_dir=td)
            order = SupplierOrder(
                order_id="ORD-DUP-1",
                marketplace="coupang",
                pd_no="P1",
                product_name="=EVIL()",
                quantity=1,
                sale_price=15000,
                supply_price=6000,
                recipient_name="+홍길동",
                recipient_phone="010-0000-0000",
                recipient_address="서울시",
                recipient_postcode="01234",
            )
            first = sup.send_order(order, dry_run=False)
            second = sup.send_order(order, dry_run=False)
            self.assertFalse(first["duplicate"])
            self.assertTrue(second["duplicate"])
            with open(first["csv_path"], encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["product_name"], "'=EVIL()")
            self.assertEqual(rows[0]["recipient_name"], "'+홍길동")


class TestPricingResearchAndOrchestrator(unittest.TestCase):
    """P1-2, P1-3, P1-5, P1-6 회귀 검증."""

    def test_sale_price_accounts_for_shipping_krw(self):
        rules = load_rules(RULES_PATH)
        p_no_ship = _sale_price(5000, 40.0, 0.108, 1000, 500000, shipping_krw=0)
        p_with_ship = _sale_price(5000, 40.0, 0.108, 1000, 500000, shipping_krw=3500)
        self.assertGreater(p_with_ship, p_no_ship)
        rules_ship = json.loads(json.dumps(rules))
        rules_ship["margin"]["shipping_krw"] = 3500
        candidate = {
            "pd_no": "99",
            "name": "배송비포함테스트",
            "brand": "테스트",
            "source": "fruit-consignment",
            "site_category": "",
            "bucket": "",
            "price_krw": 5000,
            "sold_out": False,
            "rating": 4.8,
            "review_count": 50,
            "url": "",
            "image_url": "",
        }
        scored = score_candidate(
            candidate, {"shopify_score": 80, "grade": "A"}, 5000,
            "supplier_prices.csv", rules_ship,
        )
        self.assertEqual(scored["excluded_reason"], "")
        self.assertGreaterEqual(scored["margin_coupang"]["margin_pct"], 39.0)
        self.assertGreaterEqual(scored["margin_toss"]["margin_pct"], 39.0)

    def test_mock_search_backend_runs_when_live_search_false_and_md_escaped(self):
        rules = load_rules(RULES_PATH)
        product_name = "테스트|파이프\n상품"
        item = {
            "pd_no": "1",
            "name": product_name,
            "brand": "브랜드|A",
            "source": "supplier",
            "grade": "A",
            "shopify_score": 85,
            "sale_price_coupang": 18000,
            "sale_price_toss": 17500,
            "margin_coupang": {"margin_pct": 42.0, "margin_krw": 7560},
            "margin_toss": {"margin_pct": 44.0, "margin_krw": 7700},
            "supply_price": 7000,
            "supply_price_source": "supplier_prices.csv",
            "provisional_supply_price": False,
        }
        fixture = {
            product_name: [
                {"title": "경쟁사1", "price": 21000, "reviews": 15, "rating": 4.7},
                {"title": "경쟁사2", "price": 23000, "reviews": 25, "rating": 4.6},
            ]
        }
        backends = {
            "coupang": mr.MockSearchBackend("coupang", fixture),
            "toss": mr.MockSearchBackend("toss", fixture),
        }
        res = mr.research_products([item], rules, search_backends=backends, live_search=False)
        self.assertEqual(res["items"][0]["markets"]["coupang"]["competitors"]["status"], "ok")
        with tempfile.TemporaryDirectory() as td:
            json_path = os.path.join(td, "report.json")
            md_path = os.path.join(td, "report.md")
            mr.write_research_report(res, json_path, md_path)
            content = Path(md_path).read_text(encoding="utf-8")
            self.assertIn(r"테스트\|파이프 상품", content)

    def test_trending_orchestrator_price_parsing_and_honest_status(self):
        parse_price = tao.TrendingAIOrchestrator._parse_price
        self.assertEqual(parse_price("19,800원"), 19800.0)
        self.assertEqual(parse_price(15000), 15000.0)
        self.assertIsNone(parse_price(""))
        self.assertIsNone(parse_price("가격문의"))
        orch = tao.TrendingAIOrchestrator()
        self.assertEqual(orch.get_status()["status"], "partial_simulated")

    def test_kr_beauty_robots_rfc9309_wildcards_and_comments(self):
        robots = (
            "User-agent: *\n"
            "Allow: / # allow root\n"
            "Disallow: /private/*.json$\n"
            "Disallow: /search\n"
        )
        self.assertTrue(kbs.robots_verdict(200, robots, "https://example.com", "/public")[0])
        self.assertFalse(kbs.robots_verdict(200, robots, "https://example.com", "/search?q=1")[0])
        self.assertFalse(kbs.robots_verdict(200, robots, "https://example.com", "/private/x/a.json")[0])
        self.assertTrue(kbs.robots_verdict(200, robots, "https://example.com", "/private/x/a.json2")[0])

    def test_local_ai_hub_and_kronos_honest_simulation_and_bounds(self):
        from automation.kronos_forecaster import KronosForecaster
        from automation.local_ai_engines import LocalAIHub

        hub_res = LocalAIHub().query("hello")
        self.assertTrue(hub_res["simulated"])
        self.assertEqual(hub_res["status"], "simulated_not_executed")

        kf = KronosForecaster()
        empty_res = kf.forecast_price_series([])
        self.assertEqual(empty_res["status"], "skipped_no_data")
        self.assertEqual(empty_res["projections"], [])

        falling_res = kf.forecast_price_series([10000.0, 2000.0, 100.0], days_ahead=5)
        self.assertTrue(falling_res["simulated"])
        for row in falling_res["projections"]:
            self.assertGreaterEqual(row["projected_price"], 0.0)
            self.assertGreaterEqual(row["lower_bound"], 0.0)

    def test_cleaned_scripts_have_no_hardcoded_windows_desktop_paths(self):
        cleaned = (
            "scripts/sync_obsidian.py",
            "verify_images.py",
            "strong_process.py",
            "docs/jarvis_luna_complete.py",
            "fix-obsidian-spaces.ps1",
            "setup-obsidian-backup.ps1",
        )
        for rel in cleaned:
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn(r"C:\Users\Desktop", text, f"Hardcoded Windows path in {rel}")


if __name__ == "__main__":
    unittest.main()
