"""드랍쉬핑 자동화 파이프라인 오케스트레이터.

단계:
  1. select   제품 선별 (product_selection) — 실제 수집 데이터 + 규칙
  2. list     상품 등록 — 드라이런은 계획만, --confirm 때만 실제 호출
  3. collect  주문 수집 — --mock이면 목업 주문, 아니면 --confirm 때만 조회
  4. stock    재고 확인 — 공급가 목록의 stock_quantity 기준, 모르면 "미확인"
  5. supplier 공급처 전달 — ManualSupplier 주문서 파일 생성 (자동 발송 아님)
  6. invoice  송장 전송 — 송장번호가 있는 주문만, --confirm 때만 실제 호출
  7. settle   정산 확인 — 토스 정산 조회(읽기), 쿠팡은 별도 확인 표시

규칙:
- 기본값은 드라이런 + 수동 실행이다. 드라이런에서는 네트워크를
  일절 호출하지 않는다. 읽기(주문·정산 조회)도 --confirm 때만 한다.
- cron은 포함하지 않는다. 자동 실행은 C-1 평문 자격 증명 정리와
  활성 cron 정리가 끝난 뒤에, 별도 워크플로우로 켜는 순서다.
- 상태는 로컬 JSON(data/dropship_state.json 기본값)으로 저장한다.
  이 파일은 절대 커밋하지 말 것 (.gitignore에 추가할 것).
- 상품 등록 payload는 템플릿이다. 첫 실등록 전 쿠팡·토스쇼핑
  공식 문서로 필드명을 대조할 것.
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import dropship as ds
from .market_research import research_products, write_research_report
from .product_selection import load_rules, select_products, write_selection
from .supplier import (
    ApiSupplier,
    ManualSupplier,
    SupplierOrder,
    get_supplier,
    load_supply_prices,
)

DEFAULT_RULES = "marketplace/selection_rules.yaml"
DEFAULT_STATE = "data/dropship_state.json"
DEFAULT_OUT = "out/dropship"

# TODO(verify): 토스쇼핑 API 기본 주소·인증 방식은 검증 전이다.
# 첫 실호출 전 파트너스 공식 문서로 대조할 것.


# ---------------------------------------------------------------------------
# 목업 주문 (--mock 전용, 네트워크 없음)
# ---------------------------------------------------------------------------

def mock_orders() -> list[dict]:
    """드라이런 테스트용 목업 주문 2건. 실제 주문이 아니다."""
    return [
        {
            "order_id": "MOCK-CP-001",
            "marketplace": "coupang",
            "pd_no": "MOCK-CP-001",
            "product_name": "목업 상품 A (쿠팡)",
            "quantity": 2,
            "sale_price": 19900,
            "supply_price": 12000,
            "fee_rate": 0.10,
            "shipment_box_id": "MOCK-BOX-001",
            "recipient_name": "홍길동(목업)",
            "recipient_phone": "010-0000-0000",
            "recipient_address": "목업 주소 (실제 배송지 아님)",
            "recipient_postcode": "00000",
            "invoice_number": "MOCK-INV-001",
            "delivery_company_code": "CJGLS",
        },
        {
            "order_id": "MOCK-TS-001",
            "marketplace": "toss",
            "pd_no": "MOCK-TS-001",
            "product_name": "목업 상품 B (토스쇼핑)",
            "quantity": 1,
            "sale_price": 15900,
            "supply_price": 9000,
            "fee_rate": None,
            "recipient_name": "김철수(목업)",
            "recipient_phone": "010-0000-0000",
            "recipient_address": "목업 주소 (실제 배송지 아님)",
            "recipient_postcode": "00000",
            "invoice_number": "",
            "delivery_company_code": "",
        },
    ]


# ---------------------------------------------------------------------------
# 상품 등록 payload (템플릿 — 첫 실등록 전 공식 문서 대조 필요)
# ---------------------------------------------------------------------------

def build_coupang_payload(item: dict, vendor_id: str = "") -> dict:
    """쿠팡 상품 등록 payload 템플릿."""
    return {
        "sellerProductName": item["name"],
        "vendorId": vendor_id,
        "salePrice": item["sale_price_coupang"],
        "displayCategoryCode": "",
        "vendorItemPackages": [
            {
                "vendorItemName": item["name"],
                "salePrice": item["sale_price_coupang"],
            }
        ],
        "_template_note": (
            "템플릿이다. 첫 실등록 전 쿠팡 Open API 문서로 필드명을 대조할 것. "
            "pd_no=" + str(item.get("pd_no", ""))
        ),
    }


def build_toss_payload(item: dict) -> dict:
    """토스쇼핑 상품 등록 payload 템플릿."""
    return {
        "productName": item["name"],
        "salePrice": item["sale_price_toss"],
        "_template_note": (
            "템플릿이다. 첫 실등록 전 토스쇼핑 Direct API 문서로 필드명을 "
            "대조할 것. pd_no=" + str(item.get("pd_no", ""))
        ),
    }


def _dry_run_plan(marketplace: str, method: str, url: str, body: dict | None) -> dict:
    return {
        "dry_run": True,
        "marketplace": marketplace,
        "method": method,
        "url": url,
        "body": body,
    }


# ---------------------------------------------------------------------------
# 주문 정규화 (마켓 원본 응답 -> 공통 dict)
# ---------------------------------------------------------------------------

def normalize_coupang_orders(raw: dict) -> list[dict]:
    """쿠팡 발주서 원본의 모든 orderItems를 공통 주문 dict 목록으로 펼친다."""
    data = raw.get("data", raw) if isinstance(raw, dict) else {}
    if not isinstance(data, dict):
        data = {}
    order_items = data.get("orderItems", [])
    if not isinstance(order_items, list) or not order_items:
        order_items = [{}]
    base_order_id = str(
        data.get("orderId")
        or (order_items[0].get("orderId") if isinstance(order_items[0], dict) else "")
        or (raw.get("orderId", "") if isinstance(raw, dict) else "")
    )
    results: list[dict] = []
    multi = len(order_items) > 1
    for idx, item in enumerate(order_items, start=1):
        entry = item if isinstance(item, dict) else {}
        item_suffix = str(entry.get("vendorItemId") or idx)
        order_id = f"{base_order_id}-{item_suffix}" if (multi and base_order_id) else base_order_id
        results.append({
            "order_id": order_id,
            "parent_order_id": base_order_id,
            "marketplace": "coupang",
            "pd_no": str(entry.get("sellerProductId", "")),
            "product_name": str(entry.get("sellerProductName", "")),
            "quantity": int(entry.get("shippingCount", 1) or 1),
            "sale_price": int(entry.get("salesPrice", 0) or 0),
            "shipment_box_id": str(data.get("shipmentBoxId", "")),
            "recipient_name": str(data.get("receiverName", "")),
            "recipient_phone": str(data.get("receiverContact1", "")),
            "recipient_address": str(data.get("receiverAddress", "")),
            "recipient_postcode": str(data.get("receiverZipCode", "")),
            "invoice_number": "",
            "delivery_company_code": "",
            "raw": raw,
        })
    return results


def normalize_coupang_order(raw: dict) -> dict:
    """쿠팡 발주서 원본을 공통 주문 dict 1건으로 바꾼다(단건 하위호환용)."""
    return normalize_coupang_orders(raw)[0]


def normalize_toss_order(raw: dict) -> dict:
    """토스쇼핑 주문 원본을 공통 주문 dict로 바꾼다. 모르는 형태는 원본을 남긴다."""
    data = raw.get("data", raw) if isinstance(raw, dict) else {}
    return {
        "order_id": str(data.get("orderId") or raw.get("orderId", "")),
        "marketplace": "toss",
        "pd_no": str(data.get("productId", "")),
        "product_name": str(data.get("productName", "")),
        "quantity": int(data.get("quantity", 1) or 1),
        "sale_price": int(data.get("salePrice", 0) or 0),
        "recipient_name": str(data.get("receiverName", "")),
        "recipient_phone": str(data.get("receiverPhone", "")),
        "recipient_address": str(data.get("receiverAddress", "")),
        "recipient_postcode": str(data.get("receiverPostcode", "")),
        "invoice_number": "",
        "delivery_company_code": "",
        "raw": raw,
    }


# ---------------------------------------------------------------------------
# 상태 파일
# ---------------------------------------------------------------------------

def load_state(path: str) -> dict:
    if not path or not os.path.exists(path):
        return {"orders": {}, "listed": [], "last_run": None}
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        if isinstance(state, dict):
            state.setdefault("orders", {})
            state.setdefault("listed", [])
            return state
    except (json.JSONDecodeError, OSError):
        pass
    return {"orders": {}, "listed": [], "last_run": None}


def save_state(state: dict, path: str) -> str:
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)
    return path


# ---------------------------------------------------------------------------
# 파이프라인
# ---------------------------------------------------------------------------

@dataclass
class PipelineConfig:
    marketplace: str = "both"  # "coupang" | "toss" | "both"
    max_listings: int = 5
    confirm: bool = False
    mock: bool = False
    skip_research: bool = False
    live_search: bool = False
    # --live-search-readonly: 공개 검색만 허용하고 쓰기는 그대로 잠근다.
    live_search_readonly: bool = False
    pool_path: str = "data/daiso_real/candidate_pool.json"
    demand_path: str = "data/daiso_real/shopify_demand_score.json"
    excluded_path: str = "data/daiso_real/excluded_products.json"
    rules_path: str = DEFAULT_RULES
    supply_prices_path: str = "marketplace/supplier_prices.csv"
    supplier_method: str = "manual"
    out_dir: str = DEFAULT_OUT
    state_path: str = DEFAULT_STATE
    orders_from: str = ""
    orders_to: str = ""
    vendor_id: str = ""


@dataclass
class PipelineReport:
    dry_run: bool
    steps: list[dict] = field(default_factory=list)
    selected_count: int = 0
    listed_count: int = 0
    orders_count: int = 0
    supplier_sheets: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    research_counts: dict = field(default_factory=dict)

    def add(self, stage: str, status: str, detail: str = "", data: dict | None = None):
        self.steps.append({
            "stage": stage,
            "status": status,
            "detail": detail,
            "data": data or {},
        })

    def to_dict(self) -> dict:
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dry_run": self.dry_run,
            "selected_count": self.selected_count,
            "listed_count": self.listed_count,
            "orders_count": self.orders_count,
            "research_counts": self.research_counts,
            "supplier_sheets": self.supplier_sheets,
            "errors": self.errors,
            "steps": self.steps,
        }


def _marketplaces(config: PipelineConfig) -> list[str]:
    if config.marketplace == "both":
        return ["coupang", "toss"]
    return [config.marketplace]


def _make_clients(config: PipelineConfig):
    """--confirm 때만 실제 클라이언트를 만든다. 키가 없으면 (None, None)."""
    if not config.confirm:
        return None, None
    coupang_client = toss_client = None
    try:
        from .coupang_client import CoupangClient

        coupang_client = CoupangClient()
    except (ValueError, ImportError) as e:
        coupang_client = None
    try:
        from .toss_client import TossShoppingClient

        toss_client = TossShoppingClient()
    except (ValueError, ImportError) as e:
        toss_client = None
    return coupang_client, toss_client


def run_pipeline(config: PipelineConfig) -> PipelineReport:
    """파이프라인 전체 실행. 드라이런이 기본값 (네트워크 없음)."""
    report = PipelineReport(dry_run=not config.confirm)
    os.makedirs(config.out_dir, exist_ok=True)
    state = load_state(config.state_path)

    # --- 1) 제품 선별 ------------------------------------------------------
    try:
        rules = load_rules(config.rules_path)
    except (OSError, ValueError) as e:
        report.errors.append(f"규칙 파일 오류: {e}")
        return report
    supply_prices: dict[str, dict] = {}
    if config.supply_prices_path and os.path.exists(config.supply_prices_path):
        try:
            supply_prices = load_supply_prices(config.supply_prices_path)
        except Exception as e:  # noqa: BLE001 — 파일 오류는 보고서에 남긴다
            report.errors.append(f"공급가 파일 오류: {e}")
            return report
    try:
        selection = select_products(
            config.pool_path, config.demand_path, config.excluded_path,
            rules, supply_prices=supply_prices,
            max_listings=config.max_listings,
        )
    except (OSError, ValueError, KeyError) as e:
        report.errors.append(f"제품 선별 실패: {e}")
        return report
    selection_path = os.path.join(config.out_dir, "selected_products.json")
    write_selection(selection, selection_path)
    report.selected_count = selection["counts"]["selected"]
    report.add("select", "done",
               f"선별 {selection['counts']['selected']}개 / "
               f"공급가 미확정 {selection['counts']['awaiting_supply_price']}개 / "
               f"제외 {selection['counts']['excluded']}개",
               {"file": selection_path})

    # --- 1.5) 시장 리서치 (선별 뒤, 등록 전) ------------------------------
    # 리서치에서 LIST 판정 받은 (상품, 마켓) 쌍만 등록 대상으로 넘긴다.
    # SKIP은 제외하고, REVIEW는 따로 목록에 남긴다.
    # --skip-research면 리서치를 건너뛰고 선별 상품을 그대로 등록 대상으로 한다.
    # 드라이런에서는 네트워크를 호출하지 않는다 (경쟁 데이터는 unknown).
    # 공개 검색은 --live-search + --confirm 때만, 자기 스토어 API 확인은
    # --confirm(키 있음)일 때만 한다.
    markets = _marketplaces(config)
    coupang_client, toss_client = _make_clients(config)
    research = None
    research_verdicts: dict[tuple[str, str], str] = {}
    allowed_pairs: set[tuple[str, str]] | None = None
    if config.skip_research:
        report.add("research", "skipped",
                   "--skip-research: 리서치를 건너뛰고 선별 상품을 그대로 "
                   "등록 대상으로 한다")
    else:
        try:
            research = research_products(
                selection["selected"], rules, state=state,
                clients={"coupang": coupang_client, "toss": toss_client},
                # 읽기 전용 공개 검색은 --confirm 없이도 허용한다.
                # 쓰기(등록·주문·송장·정산)는 여전히 --confirm 때만 동작한다.
                live_search=bool(config.live_search and
                                 (config.confirm or config.live_search_readonly)),
            )
            research_paths = write_research_report(
                research,
                os.path.join(config.out_dir, "research_report.json"),
                os.path.join(config.out_dir, "research_report.md"))
            report.research_counts = dict(research["counts"])
            research_verdicts = {
                (str(entry.get("pd_no", "")), market):
                    entry["verdicts_by_market"].get(market, "REVIEW")
                for entry in research["items"]
                for market in markets
            }
            allowed_pairs = {
                pair for pair, verdict in research_verdicts.items()
                if verdict == "LIST"
            }
            report.add(
                "research", "done",
                f"리서치 완료: LIST {research['counts']['LIST']}개 / "
                f"REVIEW {research['counts']['REVIEW']}개 / "
                f"SKIP {research['counts']['SKIP']}개 "
                "(LIST 판정만 등록 대상으로 넘긴다)",
                {"files": research_paths})
        except Exception as e:  # noqa: BLE001 — 리서치 실패는 보고서에 남긴다
            report.errors.append(f"시장 리서치 실패: {e}")
            report.add("research", "failed", str(e)[:300])
            # fail-closed: 리서치가 실패하면 검증 없이 자동 등록으로 넘기지 않는다.
            allowed_pairs = set()

    # --- 2) 상품 등록 ------------------------------------------------------
    for item in selection["selected"]:
        for market in markets:
            if allowed_pairs is not None and (
                    str(item.get("pd_no", "")), market) not in allowed_pairs:
                verdict = research_verdicts.get(
                    (str(item.get("pd_no", "")), market), "REVIEW")
                report.add("list", "skipped_research",
                           f"{market} 등록 제외(리서치 판정 {verdict}): "
                           f"{item['name']}")
                continue
            payload = (
                build_coupang_payload(item, config.vendor_id)
                if market == "coupang"
                else build_toss_payload(item)
            )
            if not config.confirm:
                if market == "coupang":
                    from .coupang_client import BASE_URL, PATH_CREATE_PRODUCT

                    plan = _dry_run_plan(
                        "coupang", "POST", BASE_URL + PATH_CREATE_PRODUCT, payload
                    )
                else:
                    from .toss_client import DEFAULT_BASE_URL, PATH_CREATE_PRODUCT

                    plan = _dry_run_plan(
                        "toss", "POST",
                        DEFAULT_BASE_URL + PATH_CREATE_PRODUCT, payload
                    )
                report.add("list", "dry_run",
                           f"{market} 상품 등록 계획만 작성: {item['name']}",
                           {"plan": plan})
                continue
            client = coupang_client if market == "coupang" else toss_client
            if client is None:
                report.add("list", "skipped_no_credentials",
                           f"{market} 키가 없어 상품 등록을 건너뛴다: {item['name']}")
                continue
            try:
                result = client.create_product(payload, confirm=True)
                report.listed_count += 1
                state["listed"].append({
                    "pd_no": item["pd_no"], "marketplace": market,
                    "at": datetime.now(timezone.utc).isoformat(),
                    "result": str(result)[:500],
                })
                report.add("list", "done",
                           f"{market} 상품 등록 완료: {item['name']}")
            except Exception as e:  # noqa: BLE001 — API 오류는 보고서에 남긴다
                report.errors.append(f"상품 등록 실패({market} {item['name']}): {e}")
                report.add("list", "failed", str(e)[:300])

    # --- 3) 주문 수집 ------------------------------------------------------
    orders: list[dict] = []
    if config.mock:
        orders = [o for o in mock_orders() if o["marketplace"] in markets]
        report.add("collect", "mock",
                   f"목업 주문 {len(orders)}건으로 테스트한다 (실제 주문 아님)")
    elif not config.confirm:
        report.add("collect", "dry_run_skipped",
                   "드라이런에서는 주문 조회를 하지 않는다. "
                   "--mock으로 목업 주문을 쓰거나 --confirm으로 조회할 것.")
    else:
        today = datetime.now(timezone.utc).date()
        date_from = config.orders_from or (today - timedelta(days=7)).isoformat()
        date_to = config.orders_to or today.isoformat()
        if "coupang" in markets and coupang_client is not None:
            try:
                raw = coupang_client.list_orders(date_from, date_to)
                items = raw.get("data", []) if isinstance(raw, dict) else []
                for entry in items if isinstance(items, list) else []:
                    orders.extend(normalize_coupang_orders(entry))
                report.add("collect", "done",
                           f"쿠팡 주문 {len(orders)}건 수집 ({date_from}~{date_to})")
            except Exception as e:  # noqa: BLE001
                report.errors.append(f"쿠팡 주문 수집 실패: {e}")
                report.add("collect", "failed", str(e)[:300])
        if "toss" in markets and toss_client is not None:
            before = len(orders)
            try:
                raw = toss_client.list_orders(date_from, date_to)
                items = raw.get("data", []) if isinstance(raw, dict) else []
                for entry in items if isinstance(items, list) else []:
                    orders.append(normalize_toss_order(entry))
                report.add("collect", "done",
                           f"토스쇼핑 주문 {len(orders) - before}건 수집")
            except Exception as e:  # noqa: BLE001
                report.errors.append(f"토스쇼핑 주문 수집 실패: {e}")
                report.add("collect", "failed", str(e)[:300])
        if coupang_client is None and toss_client is None:
            report.add("collect", "skipped_no_credentials",
                       "마켓 키가 없어 주문 수집을 건너뛴다.")
    report.orders_count = len(orders)

    # --- 4~6) 재고 확인 -> 공급처 전달 -> 송장 전송 -------------------------
    supplier = get_supplier(config.supplier_method, config.out_dir)
    if isinstance(supplier, ManualSupplier):
        supplier.set_prices(supply_prices)
    margin_rules = rules.get("margin", {}) if isinstance(rules, dict) else {}
    for raw_order in orders:
        order_id = str(raw_order.get("order_id", ""))
        market = str(raw_order.get("marketplace", ""))
        prev_order = state.get("orders", {}).get(order_id)
        if isinstance(prev_order, dict) and prev_order.get("status") in (
                "supplier_sent", "invoiced", "settled"):
            report.add("supplier", "skipped_duplicate",
                       f"{order_id}: 이미 처리된 주문(상태 {prev_order.get('status')})이라 건너뛴다")
            continue
        fee_rate = raw_order.get("fee_rate")
        if fee_rate is None and market in ("coupang", "toss"):
            rule_rate = margin_rules.get(f"fee_rate_{market}")
            if rule_rate is not None:
                fee_rate = float(rule_rate)
        supply_price = int(raw_order.get("supply_price") or 0)
        if not supply_price and raw_order.get("pd_no"):
            quote = supply_prices.get(str(raw_order["pd_no"]))
            if quote and quote.get("supply_price_krw") is not None:
                supply_price = int(quote["supply_price_krw"])
        d_order = ds.DropshipOrder(
            order_id=order_id,
            marketplace=market,
            product_name=str(raw_order.get("product_name", "")),
            quantity=int(raw_order.get("quantity") or 1),
            sale_price=int(raw_order.get("sale_price") or 0),
            supply_price=supply_price,
            fee_rate=fee_rate,
        )
        # 4) 재고 확인
        stock_status = "unconfirmed"
        stock = None
        if isinstance(supplier, ManualSupplier):
            stock = supplier.check_stock(str(raw_order.get("pd_no", "")),
                                         d_order.quantity)
        if stock is not None:
            try:
                if ds.check_stock(d_order, stock):
                    stock_status = "confirmed"
                else:
                    stock_status = "short"
            except ds.DropshipError as e:
                report.add("stock", "failed", f"{order_id}: {e}")
                state["orders"][order_id] = d_order.to_dict()
                continue
            if stock_status == "short":
                report.add("stock", "short",
                           f"{order_id}: 재고 부족(보유 {stock} < 주문 {d_order.quantity}) — 발주 중단")
                state["orders"][order_id] = d_order.to_dict()
                continue
        else:
            report.add("stock", "unconfirmed",
                       f"{order_id}: 공급처 재고 미확인 — 주문서에 표시하고 직접 확인할 것")

        # 5) 공급처 전달 (주문서 파일)
        s_order = SupplierOrder(
            order_id=order_id,
            marketplace=market,
            pd_no=str(raw_order.get("pd_no", "")),
            product_name=d_order.product_name,
            quantity=d_order.quantity,
            sale_price=d_order.sale_price,
            supply_price=supply_price,
            recipient_name=str(raw_order.get("recipient_name", "")),
            recipient_phone=str(raw_order.get("recipient_phone", "")),
            recipient_address=str(raw_order.get("recipient_address", "")),
            recipient_postcode=str(raw_order.get("recipient_postcode", "")),
            stock_status=stock_status,
        )
        if isinstance(supplier, ApiSupplier):
            report.add("supplier", "todo",
                       f"{order_id}: 공급처 API 미연결 — ManualSupplier를 쓸 것")
            state["orders"][order_id] = d_order.to_dict()
            continue
        try:
            sheet = supplier.send_order(s_order, dry_run=not config.confirm)
        except Exception as e:  # noqa: BLE001
            report.errors.append(f"공급처 주문서 실패({order_id}): {e}")
            report.add("supplier", "failed", str(e)[:300])
            state["orders"][order_id] = d_order.to_dict()
            continue
        if sheet["csv_path"] not in report.supplier_sheets:
            report.supplier_sheets.append(sheet["csv_path"])
        if config.confirm:
            if d_order.status == ds.OrderStatus.COLLECTED:
                d_order.transition(
                    ds.OrderStatus.STOCK_CHECKED,
                    "공급처 재고 미확인(주문서 수동 확인 전제)",
                )
            d_order.transition(ds.OrderStatus.SUPPLIER_SENT, "공급처 주문서 전달")
            report.add("supplier", "done", f"{order_id}: 주문서 파일 생성")
        else:
            report.add("supplier", "dry_run",
                       f"{order_id}: 주문서 초안(DRAFT)만 만들었다")

        # 6) 송장 전송 (송장번호가 있는 주문만)
        invoice_no = str(raw_order.get("invoice_number", ""))
        delivery_code = str(raw_order.get("delivery_company_code", ""))
        if not invoice_no or not delivery_code:
            report.add("invoice", "awaiting_invoice",
                       f"{order_id}: 송장번호 없음 — 공급처 발송 뒤에 입력할 것")
            state["orders"][order_id] = d_order.to_dict()
            continue
        if not config.confirm:
            if market == "coupang":
                from .coupang_client import BASE_URL
                from .coupang_client import _invoice_path

                plan = _dry_run_plan(
                    "coupang", "POST",
                    BASE_URL + _invoice_path(
                        str(raw_order.get("shipment_box_id", order_id))),
                    {"deliveryCompanyCode": delivery_code,
                     "invoiceNumber": invoice_no},
                )
            else:
                from .toss_client import DEFAULT_BASE_URL, _invoice_path

                plan = _dry_run_plan(
                    "toss", "POST",
                    DEFAULT_BASE_URL + _invoice_path(order_id),
                    {"deliveryCompanyCode": delivery_code,
                     "invoiceNumber": invoice_no},
                )
            report.add("invoice", "dry_run",
                       f"{order_id}: 송장 전송 계획만 작성", {"plan": plan})
            state["orders"][order_id] = d_order.to_dict()
            continue
        client = coupang_client if market == "coupang" else toss_client
        if client is None:
            report.add("invoice", "skipped_no_credentials",
                       f"{order_id}: 키가 없어 송장 전송을 건너뛴다")
            state["orders"][order_id] = d_order.to_dict()
            continue
        try:
            if market == "coupang":
                client.upload_invoice(
                    str(raw_order.get("shipment_box_id", order_id)),
                    delivery_code, invoice_no, confirm=True)
            else:
                client.upload_invoice(order_id, delivery_code, invoice_no,
                                      confirm=True)
            d_order.transition(ds.OrderStatus.INVOICED, "송장 전송 완료")
            report.add("invoice", "done", f"{order_id}: 송장 전송 완료")
        except Exception as e:  # noqa: BLE001
            report.errors.append(f"송장 전송 실패({order_id}): {e}")
            report.add("invoice", "failed", str(e)[:300])
        state["orders"][order_id] = d_order.to_dict()

    # --- 7) 정산 확인 ------------------------------------------------------
    if not config.confirm:
        # 드라이런 정산 '추정': 실제 정산 조회 API는 호출하지 않고,
        # 이미 처리된 주문의 판매가·공급가·수수료(주문 dict에 저장됨)로
        # 예상 순익만 계산한다. 실제 정산 금액이 아니다.
        # 드라이런에서는 주문이 상태 전이를 하지 않는다(전이는 --confirm
        # 때만). 공급처 DRAFT 시트까지 간 주문은 상태가 'collected'에
        # 머물러도 처리된 것으로 보고 추정에 포함한다. 없으면 드라이런
        # 추정이 항상 0건이 된다.
        drafted_ids: set[str] = set()
        for sheet_path in report.supplier_sheets:
            try:
                with open(sheet_path, encoding="utf-8-sig") as fh:
                    for row in csv.DictReader(fh):
                        if row.get("order_id"):
                            drafted_ids.add(str(row["order_id"]))
            except OSError:
                continue
        estimates = []
        total_net = 0
        for oid, od in state.get("orders", {}).items():
            status = od.get("status")
            if status in ("stock_checked", "supplier_sent", "invoiced"):
                pass
            elif status == "collected" and oid in drafted_ids:
                pass
            else:
                continue
            qty = int(od.get("quantity") or 0)
            sale = int(od.get("sale_price") or 0)
            supply = int(od.get("supply_price") or 0)
            fee_each = int(od.get("fee") or 0)
            net = int(od.get("margin_total") or 0)
            total_net += net
            estimates.append({"order_id": oid, "revenue": sale * qty,
                              "fee": fee_each * qty, "supply": supply * qty,
                              "net_margin": net})
        report.add("settle", "dry_run_estimate",
                   f"드라이런 정산 추정 {len(estimates)}건, 예상 순익 합계 "
                   f"{total_net}원 (실제 정산 조회 아님 — 계산값)",
                   {"estimates": estimates, "total_net_margin": total_net})
    else:
        if "toss" in markets and toss_client is not None:
            try:
                result = toss_client.list_settlements()
                report.add("settle", "done",
                           "토스쇼핑 정산 조회 완료",
                           {"result": str(result)[:500]})
            except Exception as e:  # noqa: BLE001
                report.errors.append(f"토스쇼핑 정산 조회 실패: {e}")
                report.add("settle", "failed", str(e)[:300])
        if "coupang" in markets:
            report.add("settle", "manual_check",
                       "쿠팡 정산은 WING 정산 메뉴에서 별도로 확인할 것 "
                       "(정산 조회 API 미구현).")

    # --- 상태·보고서 저장 --------------------------------------------------
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    save_state(state, config.state_path)
    report_path = os.path.join(config.out_dir, "pipeline_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)
    report.add("report", "done", f"보고서 저장: {report_path}")
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI. 기본값은 드라이런 + 수동 실행. --confirm을 줘야 실제 호출한다."""
    import argparse

    parser = argparse.ArgumentParser(
        description="쿠팡·토스쇼핑 드랍쉬핑 자동화 파이프라인 (기본값 드라이런)")
    parser.add_argument("--dry-run", action="store_true",
                        help="드라이런 강제 (--confirm과 함께 주면 드라이런이 이긴다)")
    parser.add_argument("--confirm", action="store_true",
                        help="실제 API 호출 허용 (읽기·쓰기 모두)")
    parser.add_argument("--marketplace", choices=["coupang", "toss", "both"],
                        default="both")
    parser.add_argument("--max-listings", type=int, default=5)
    parser.add_argument("--mock", action="store_true",
                        help="목업 주문 2건으로 전체 흐름을 테스트한다")
    parser.add_argument("--skip-research", action="store_true",
                        help="시장 리서치를 건너뛰고 선별 상품을 그대로 등록 대상으로 한다")
    parser.add_argument("--live-search", action="store_true",
                        help="공개 검색을 실제로 호출한다 (--confirm 또는 "
                             "--live-search-readonly와 함께 써야 한다)")
    parser.add_argument("--live-search-readonly", action="store_true",
                        help="공개 검색만 허용하고 쓰기는 잠근 채로 실행한다 "
                             "(--confirm 없이 리서치 경쟁 확인용)")
    parser.add_argument("--pool", default="data/daiso_real/candidate_pool.json")
    parser.add_argument("--demand", default="data/daiso_real/shopify_demand_score.json")
    parser.add_argument("--excluded", default="data/daiso_real/excluded_products.json")
    parser.add_argument("--rules", default=DEFAULT_RULES)
    parser.add_argument("--supply-prices", default="marketplace/supplier_prices.csv")
    parser.add_argument("--supplier-method", choices=["manual", "api"],
                        default="manual")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--state", default=DEFAULT_STATE)
    parser.add_argument("--orders-from", default="")
    parser.add_argument("--orders-to", default="")
    parser.add_argument("--vendor-id", default="")
    args = parser.parse_args(argv)

    # 플래그가 없으면 드라이런이다. --confirm을 줘야 실제 호출한다.
    # --dry-run을 함께 주면 드라이런이 이긴다.
    config = PipelineConfig(
        marketplace=args.marketplace,
        max_listings=args.max_listings,
        confirm=bool(args.confirm and not args.dry_run),
        mock=args.mock,
        skip_research=args.skip_research,
        live_search=args.live_search,
        live_search_readonly=args.live_search_readonly,
        pool_path=args.pool,
        demand_path=args.demand,
        excluded_path=args.excluded,
        rules_path=args.rules,
        supply_prices_path=args.supply_prices,
        supplier_method=args.supplier_method,
        out_dir=args.out,
        state_path=args.state,
        orders_from=args.orders_from,
        orders_to=args.orders_to,
        vendor_id=args.vendor_id,
    )
    report = run_pipeline(config)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    if report.errors:
        print(f"[경고] 오류 {len(report.errors)}건이 있다. 보고서를 확인할 것.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
