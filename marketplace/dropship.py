"""드랍쉬핑 흐름 뼈대 (쿠팡·토스쇼핑 공통).

흐름 (상태 머신):
  COLLECTED        주문 수집 (마켓에서 발주서 조회)
  -> STOCK_CHECKED 재고 확인 (공급처 재고 확인 — TODO, 아직 미구현)
  -> SUPPLIER_SENT 공급처에 발주 전달 (TODO 스텁 — 실제 호출 없음)
  -> INVOICED      송장 전송 (공급처가 준 송장번호를 마켓에 전송)
  -> SETTLED       정산 확인 (마켓 정산 조회)
  -> FAILED / CANCELLED (어느 단계에서든 실패·취소)

규칙:
- 공급처 정보(연락처·발주 방식·공급가 목록)는 아직 입력되지 않았다.
  `notify_supplier()`는 TODO 스텁이며, 공급처 정보가 들어오기 전에는
  NotImplementedError를 낸다. 실제 공급처 호출을 만들지 않았다.
- 마진 = 판매가 - 공급가 - 수수료. 수수료는 마켓·카테고리별로
  다르므로, 쿠팡은 수수료율을 반드시 명시적으로 넘겨야 하고,
  토스쇼핑 기본값은 8%(VAT 별도)이다. 기본값은 가이드·계약으로
  확인할 것.
- 모든 쓰기 단계는 기본값 드라이런이다. confirm=True(--confirm)가
  있을 때만 클라이언트의 실제 호출이 일어난다. 드라이런에서는
  네트워크를 호출하지 않고 계획만 반환한다.
- 이 파일은 상태 전이와 마진 계산만 한다. 마켓 API 호출은
  coupang_client / toss_client가 한다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum

# --- 수수료율 (기본값 — 계약·카테고리로 반드시 확인할 것) ---
# 토스쇼핑: 상품판매수수료 8%(VAT 별도) + 결제수수료 별도.
# 쿠팡: 카테고리·배송 방식별로 달라 고정 기본값이 없다. 호출 시 명시할 것.
TOSS_FEE_RATE_DEFAULT = 0.08
COUPANG_FEE_RATE_DEFAULT = None  # 반드시 명시적으로 넘길 것


class OrderStatus(str, Enum):
    COLLECTED = "collected"
    STOCK_CHECKED = "stock_checked"
    SUPPLIER_SENT = "supplier_sent"
    INVOICED = "invoiced"
    SETTLED = "settled"
    FAILED = "failed"
    CANCELLED = "cancelled"


# 허용되는 상태 전이
ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.COLLECTED: {OrderStatus.STOCK_CHECKED, OrderStatus.FAILED, OrderStatus.CANCELLED},
    OrderStatus.STOCK_CHECKED: {OrderStatus.SUPPLIER_SENT, OrderStatus.FAILED, OrderStatus.CANCELLED},
    OrderStatus.SUPPLIER_SENT: {OrderStatus.INVOICED, OrderStatus.FAILED, OrderStatus.CANCELLED},
    OrderStatus.INVOICED: {OrderStatus.SETTLED, OrderStatus.FAILED},
    OrderStatus.SETTLED: set(),
    OrderStatus.FAILED: set(),
    OrderStatus.CANCELLED: set(),
}


class DropshipError(RuntimeError):
    """드랍쉬핑 흐름 오류 (잘못된 상태 전이, 공급처 미입력 등)."""


def fee_for(marketplace: str, sale_price: int, fee_rate: float | None = None) -> int:
    """수수료(원). sale_price * fee_rate를 반올림한다.

    marketplace: "coupang" | "toss" (그 외는 fee_rate 필수).
    쿠팡은 fee_rate를 반드시 넘겨야 한다. 토스쇼핑은 기본값 8%.
    """
    if fee_rate is None:
        if marketplace == "toss":
            fee_rate = TOSS_FEE_RATE_DEFAULT
        elif marketplace == "coupang":
            raise DropshipError(
                "쿠팡 수수료율은 카테고리별로 달라 기본값이 없다. "
                "fee_rate를 명시적으로 넘길 것."
            )
        else:
            raise DropshipError(f"알 수 없는 마켓: {marketplace}")
    if fee_rate < 0 or fee_rate >= 1:
        raise DropshipError(f"수수료율 범위 오류: {fee_rate}")
    return int(round(sale_price * fee_rate))


def calc_margin(sale_price: int, supply_price: int, fee: int) -> int:
    """마진(원) = 판매가 - 공급가 - 수수료. 음수면 적자다."""
    return int(sale_price) - int(supply_price) - int(fee)


@dataclass
class DropshipOrder:
    order_id: str
    marketplace: str  # "coupang" | "toss"
    product_name: str = ""
    quantity: int = 1
    sale_price: int = 0        # 개당 판매가(원)
    supply_price: int = 0      # 개당 공급가(원)
    fee_rate: float | None = None
    status: OrderStatus = OrderStatus.COLLECTED
    shipment_box_id: str = ""  # 쿠팡 발주서 식별자 (송장 전송용)
    invoice_number: str = ""
    delivery_company_code: str = ""
    history: list[str] = field(default_factory=list)

    def transition(self, next_status: OrderStatus, note: str = "") -> None:
        allowed = ALLOWED_TRANSITIONS.get(self.status, set())
        if next_status not in allowed:
            raise DropshipError(
                f"잘못된 상태 전이: {self.status.value} -> {next_status.value} "
                f"(주문 {self.order_id})"
            )
        self.status = next_status
        self.history.append(f"{next_status.value}" + (f": {note}" if note else ""))

    def fee(self) -> int:
        return fee_for(self.marketplace, self.sale_price, self.fee_rate)

    def margin_per_unit(self) -> int:
        return calc_margin(self.sale_price, self.supply_price, self.fee())

    def margin_total(self) -> int:
        return self.margin_per_unit() * int(self.quantity)

    def to_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "marketplace": self.marketplace,
            "product_name": self.product_name,
            "quantity": self.quantity,
            "sale_price": self.sale_price,
            "supply_price": self.supply_price,
            "fee_rate": self.fee_rate,
            "fee": self.fee(),
            "margin_per_unit": self.margin_per_unit(),
            "margin_total": self.margin_total(),
            "status": self.status.value,
            "history": list(self.history),
        }


def check_stock(order: DropshipOrder, available: int | None) -> bool:
    """재고 확인 단계. available이 None이면 확인 불가로 실패 처리한다.

    TODO: 공급처 재고 조회 API가 들어오면 이 함수를 그 호출로 교체할 것.
    지금은 호출자가 수량을 직접 넣어주는 방식이다.
    """
    if available is None:
        raise DropshipError(f"재고 확인 불가 (주문 {order.order_id}): 공급처 재고 미연결")
    if available < order.quantity:
        order.transition(OrderStatus.FAILED, f"재고 부족: 보유 {available} < 주문 {order.quantity}")
        return False
    order.transition(OrderStatus.STOCK_CHECKED, f"재고 확인: 보유 {available}")
    return True


def notify_supplier(order: DropshipOrder, supplier: dict | None = None) -> dict:
    """공급처에 발주 전달 — TODO 스텁. 실제 호출을 만들지 않았다.

    공급처 정보(업체명·연락처·발주 방식·공급가)가 입력되기 전에는
    NotImplementedError를 낸다. 공급처가 정해지면, 이 함수를 공급처
    발주 방식(메일·메신저·전용 API 중 하나)으로 구현할 것.
    """
    if not supplier:
        raise NotImplementedError(
            "공급처 정보 미입력: 공급처 업체명·연락처·발주 방식을 "
            "입력해야 발주 전달을 구현할 수 있다. (TODO)"
        )
    # 공급처 정보가 들어오면 여기서 발주 전달을 구현한다.
    # 지금은 드라이런 계획만 반환한다.
    return {
        "dry_run": True,
        "action": "notify_supplier",
        "order_id": order.order_id,
        "supplier": supplier.get("name", ""),
    }


def run_dropship(
    order: DropshipOrder,
    coupang_client=None,
    toss_client=None,
    confirm: bool = False,
    available_stock: int | None = None,
    supplier: dict | None = None,
) -> dict:
    """드랍쉬핑 1건 실행 (드라이런이 기본값).

    단계: 재고 확인 -> 공급처 전달 -> 송장 전송 -> 정산 확인.
    confirm=False면 쓰기 단계는 계획만 반환하고 상태를 바꾸지 않는다.
    마켓 클라이언트는 해당 마켓에 맞는 것만 넘기면 된다.
    """
    client = coupang_client if order.marketplace == "coupang" else toss_client
    if client is None:
        raise DropshipError(f"{order.marketplace} 클라이언트가 없다.")

    steps: list[dict] = []

    # 1) 재고 확인
    if not check_stock(order, available_stock):
        return {"order": order.to_dict(), "steps": steps, "done": False}

    # 2) 공급처 전달 (TODO 스텁 — 공급처 정보 없으면 여기서 중단)
    try:
        plan = notify_supplier(order, supplier)
    except NotImplementedError as e:
        order.transition(OrderStatus.FAILED, str(e))
        return {"order": order.to_dict(), "steps": steps, "done": False, "error": str(e)}
    steps.append(plan)
    if not confirm:
        return {
            "dry_run": True,
            "order": order.to_dict(),
            "steps": steps,
            "note": "드라이런: 공급처 전달·송장 전송을 하지 않았다. --confirm을 줄 것.",
        }
    order.transition(OrderStatus.SUPPLIER_SENT, "공급처 전달 완료")

    # 3) 송장 전송 — 송장번호가 있어야 한다.
    if not order.invoice_number or not order.delivery_company_code:
        order.transition(OrderStatus.FAILED, "송장번호·택배사 코드 없음")
        return {"order": order.to_dict(), "steps": steps, "done": False}
    if order.marketplace == "coupang":
        if not order.shipment_box_id:
            order.transition(OrderStatus.FAILED, "shipment_box_id 없음")
            return {"order": order.to_dict(), "steps": steps, "done": False}
        result = client.upload_invoice(
            order.shipment_box_id,
            order.delivery_company_code,
            order.invoice_number,
            confirm=True,
        )
    else:
        result = client.upload_invoice(
            order.order_id,
            order.delivery_company_code,
            order.invoice_number,
            confirm=True,
        )
    steps.append(result)
    order.transition(OrderStatus.INVOICED, "송장 전송 완료")

    # 4) 정산 확인은 별도 배치에서 한다 (당일 정산이 안 되므로).
    return {"order": order.to_dict(), "steps": steps, "done": True,
            "note": "송장 전송까지 완료. 정산은 D+2 이후 별도 확인."}


def main(argv: list[str] | None = None) -> int:
    """CLI: 마진 계산 + 드라이런 테스트만 한다."""
    import argparse

    parser = argparse.ArgumentParser(description="드랍쉬핑 흐름 테스트 (드라이런)")
    parser.add_argument("--marketplace", choices=["coupang", "toss"], default="toss")
    parser.add_argument("--sale-price", type=int, default=0)
    parser.add_argument("--supply-price", type=int, default=0)
    parser.add_argument("--fee-rate", type=float, default=None)
    parser.add_argument("--quantity", type=int, default=1)
    args = parser.parse_args(argv)

    order = DropshipOrder(
        order_id="DRYRUN-001",
        marketplace=args.marketplace,
        product_name="테스트 상품",
        quantity=args.quantity,
        sale_price=args.sale_price,
        supply_price=args.supply_price,
        fee_rate=args.fee_rate,
    )
    print(json.dumps(order.to_dict(), ensure_ascii=False, indent=2))
    if order.margin_total() < 0:
        print("[경고] 마진이 음수(적자)다. 판매가·공급가·수수료율을 확인할 것.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
