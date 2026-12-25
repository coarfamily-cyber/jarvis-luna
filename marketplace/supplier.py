"""공급처 어댑터 — 발주 전달 방식.

ManualSupplier (기본):
  공급처에 보낼 주문서를 CSV/JSON 파일로 만든다. 실제 발주 호출
  (메일·메신저·전용 API)은 하지 않는다. 사용자가 파일을 확인하고
  직접 전달한다. 드라이런에서도 파일은 만든다. 단, 드라이런 파일은
  이름에 DRAFT를 붙여 실제 발주용과 구분한다.
  재고 확인은 supplier_prices.csv의 stock_quantity를 본다.
  수량이 비어 있으면 재고는 "미확인"으로 처리한다 (추정하지 않는다).

ApiSupplier:
  TODO 스텁. 공급처 API가 정해지기 전에는 NotImplementedError를 낸다.
  실제 공급처 호출을 만들지 않았다.

공급가 파일 (supplier_prices.csv) 형식:
  pd_no,product_name,supply_price_krw,stock_quantity,supplier_name,note
  - supply_price_krw: 공급처 확정 단가(원). 비어 있으면 해당 상품은
    공급가 미확정으로 처리한다.
  - stock_quantity: 공급처 보유 수량. 비어 있으면 미확인.
  - 이 파일은 실제 값을 담으므로 절대 커밋하지 말 것.
    marketplace/supplier_prices.example.csv는 헤더만 있는 예시다.
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone


class SupplierError(RuntimeError):
    """공급처 처리 오류."""


@dataclass
class SupplierOrder:
    """공급처에 전달할 발주 1건."""
    order_id: str
    marketplace: str  # "coupang" | "toss"
    pd_no: str = ""
    product_name: str = ""
    quantity: int = 1
    sale_price: int = 0       # 개당 판매가(원)
    supply_price: int = 0     # 개당 공급가(원)
    recipient_name: str = ""
    recipient_phone: str = ""
    recipient_address: str = ""
    recipient_postcode: str = ""
    memo: str = ""
    stock_status: str = ""    # "confirmed" | "unconfirmed" | "short"
    history: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "marketplace": self.marketplace,
            "pd_no": self.pd_no,
            "product_name": self.product_name,
            "quantity": self.quantity,
            "sale_price": self.sale_price,
            "supply_price": self.supply_price,
            "supply_total": self.supply_price * self.quantity,
            "recipient_name": self.recipient_name,
            "recipient_phone": self.recipient_phone,
            "recipient_address": self.recipient_address,
            "recipient_postcode": self.recipient_postcode,
            "memo": self.memo,
            "stock_status": self.stock_status,
            "history": list(self.history),
        }


def load_supply_prices(path: str) -> dict[str, dict]:
    """공급가 CSV를 읽는다 -> {pd_no: {supply_price_krw, stock_quantity, ...}}.

    빈 줄·# 주석 줄은 건너뛴다. 숫자가 아닌 행이 있으면 명확한 오류를 낸다.
    """
    prices: dict[str, dict] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(
            (row for row in f if row.strip() and not row.lstrip().startswith("#"))
        )
        if not reader.fieldnames or "pd_no" not in reader.fieldnames:
            raise SupplierError(
                f"공급가 파일 형식이 아니다 (pd_no 열 없음): {path}"
            )
        for line_no, row in enumerate(reader, start=2):
            pd_no = (row.get("pd_no") or "").strip()
            if not pd_no:
                continue
            raw_price = (row.get("supply_price_krw") or "").strip()
            raw_stock = (row.get("stock_quantity") or "").strip()
            supply_price = None
            if raw_price:
                try:
                    supply_price = int(raw_price)
                except ValueError:
                    raise SupplierError(
                        f"공급가 숫자 오류 ({path} {line_no}행, pd_no={pd_no}): "
                        f"{raw_price!r}"
                    )
            stock = None
            if raw_stock:
                try:
                    stock = int(raw_stock)
                except ValueError:
                    raise SupplierError(
                        f"재고 숫자 오류 ({path} {line_no}행, pd_no={pd_no}): "
                        f"{raw_stock!r}"
                    )
            prices[pd_no] = {
                "supply_price_krw": supply_price,
                "stock_quantity": stock,
                "supplier_name": (row.get("supplier_name") or "").strip(),
                "product_name": (row.get("product_name") or "").strip(),
                "note": (row.get("note") or "").strip(),
            }
    return prices


class ManualSupplier:
    """수동 공급처: 주문서 파일을 만든다. 네트워크 호출을 하지 않는다."""

    ORDER_CSV_FIELDS = [
        "order_id", "marketplace", "pd_no", "product_name", "quantity",
        "sale_price", "supply_price", "supply_total",
        "recipient_name", "recipient_phone", "recipient_address",
        "recipient_postcode", "stock_status", "memo",
    ]

    def __init__(self, out_dir: str, name: str = "manual") -> None:
        self.out_dir = out_dir
        self.name = name
        self._prices: dict[str, dict] = {}

    def set_prices(self, prices: dict[str, dict]) -> None:
        self._prices = prices

    def check_stock(self, pd_no: str, quantity: int) -> int | None:
        """보유 수량을 반환한다. 모르면 None (미확인)."""
        quote = self._prices.get(str(pd_no))
        if not quote:
            return None
        return quote.get("stock_quantity")

    def _sheet_paths(self, dry_run: bool) -> tuple[str, str]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        tag = "DRAFT_" if dry_run else ""
        os.makedirs(self.out_dir, exist_ok=True)
        base = os.path.join(self.out_dir, f"supplier_orders_{tag}{stamp}")
        return base + ".csv", base + ".json"

    @staticmethod
    def _safe_csv_cell(value):
        """엑셀 CSV 수식 인젝션(=, +, -, @, 탭/개행 시작) 방어."""
        if not isinstance(value, str):
            return value
        if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
            return "'" + value
        return value

    def send_order(self, order: SupplierOrder, dry_run: bool = True) -> dict:
        """주문서 파일에 1행을 추가한다. 실제 발송은 하지 않는다.

        dry_run=True면 DRAFT 파일에 쓰고, False면 발주용 파일에 쓴다.
        두 경우 모두 네트워크를 호출하지 않는다. 같은 날 같은 order_id가
        이미 기록돼 있으면 중복 행을 추가하지 않는다.
        """
        csv_path, json_path = self._sheet_paths(dry_run)
        row = order.to_dict()
        orders: list[dict] = []
        if os.path.exists(json_path):
            try:
                with open(json_path, encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, list):
                        orders = loaded
            except (json.JSONDecodeError, OSError):
                orders = []
        already = any(
            isinstance(item, dict) and str(item.get("order_id", "")) == str(order.order_id)
            for item in orders
        )
        if not already and os.path.exists(csv_path):
            try:
                with open(csv_path, encoding="utf-8-sig", newline="") as f:
                    for existing_row in csv.DictReader(f):
                        if str(existing_row.get("order_id", "")) == str(order.order_id):
                            already = True
                            break
            except OSError:
                pass
        if already:
            return {
                "dry_run": dry_run,
                "action": "supplier_order_sheet",
                "supplier": self.name,
                "order_id": order.order_id,
                "csv_path": csv_path,
                "json_path": json_path,
                "duplicate": True,
                "note": "이미 오늘 주문서에 기록된 order_id라 중복 추가를 건너뛰었다.",
            }
        csv_row = {
            k: self._safe_csv_cell(row.get(k, ""))
            for k in self.ORDER_CSV_FIELDS
        }
        exists = os.path.exists(csv_path)
        with open(csv_path, "a", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=self.ORDER_CSV_FIELDS)
            if not exists:
                writer.writeheader()
            writer.writerow(csv_row)
        orders.append(row)
        tmp_json = json_path + ".tmp"
        with open(tmp_json, "w", encoding="utf-8") as f:
            json.dump(orders, f, ensure_ascii=False, indent=2)
        os.replace(tmp_json, json_path)
        order.history.append(
            f"supplier_sheet:{os.path.basename(csv_path)}"
            + (" (DRAFT)" if dry_run else "")
        )
        return {
            "dry_run": dry_run,
            "action": "supplier_order_sheet",
            "supplier": self.name,
            "order_id": order.order_id,
            "csv_path": csv_path,
            "json_path": json_path,
            "duplicate": False,
            "note": (
                "드라이런: 주문서 초안만 만들었다. 직접 확인하고 전달할 것."
                if dry_run
                else "주문서를 만들었다. 공급처에 직접 전달할 것 (자동 발송 아님)."
            ),
        }


class ApiSupplier:
    """공급처 API 어댑터 — TODO 스텁.

    공급처 API(업체·인증·발주 엔드포인트)가 정해지기 전에는
    NotImplementedError를 낸다. 실제 호출을 만들지 않았다.
    """

    def __init__(self, name: str = "api") -> None:
        self.name = name

    def check_stock(self, pd_no: str, quantity: int) -> int | None:
        raise NotImplementedError(
            "공급처 API 미연결: 공급처 API가 정해지기 전에는 재고 조회를 할 수 없다. "
            "(TODO) ManualSupplier를 쓸 것."
        )

    def send_order(self, order: SupplierOrder, dry_run: bool = True) -> dict:
        raise NotImplementedError(
            "공급처 API 미연결: 공급처 업체명·연락처·발주 방식을 입력해야 "
            "발주 전달을 구현할 수 있다. (TODO)"
        )


def get_supplier(method: str, out_dir: str) -> ManualSupplier | ApiSupplier:
    """발주 방식(method)으로 공급처 어댑터를 고른다. 기본값은 manual."""
    method = (method or "manual").strip().lower()
    if method == "manual":
        return ManualSupplier(out_dir)
    if method == "api":
        return ApiSupplier()
    raise SupplierError(f"알 수 없는 공급처 방식: {method!r} (manual | api)")


def main(argv: list[str] | None = None) -> int:
    """CLI: 공급가 파일 읽기 + 주문서 초안 생성 테스트."""
    import argparse

    parser = argparse.ArgumentParser(description="공급처 어댑터 테스트 (드라이런)")
    parser.add_argument("--prices", default="marketplace/supplier_prices.csv")
    parser.add_argument("--out", default="out/dropship")
    args = parser.parse_args(argv)

    if not os.path.exists(args.prices):
        print(f"[알림] 공급가 파일이 없다: {args.prices}")
        print("marketplace/supplier_prices.example.csv 형식을 보고 만들 것.")
        return 0
    prices = load_supply_prices(args.prices)
    print(f"공급가 {len(prices)}건 로딩 완료")
    supplier = ManualSupplier(args.out)
    supplier.set_prices(prices)
    order = SupplierOrder(
        order_id="TEST-001", marketplace="toss", pd_no="TEST",
        product_name="테스트 상품", quantity=1,
        sale_price=20000, supply_price=12000,
        recipient_name="테스트", recipient_address="테스트 주소",
    )
    result = supplier.send_order(order, dry_run=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
