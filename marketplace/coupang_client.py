"""쿠팡 WING Open API 클라이언트 (드랍쉬핑용, 준비 단계).

인증: HMAC-SHA256. 쿠팡 WING에서 발급받는 업체코드·Access Key·
Secret Key를 환경변수에서만 읽는다. 코드에 값을 적지 않는다.

필수 환경변수:
- COUPANG_VENDOR_ID    : 업체코드 (vendorId)
- COUPANG_ACCESS_KEY   : Access Key
- COUPANG_SECRET_KEY   : Secret Key (절대 커밋·공유 금지)

호출 주소: https://api-gateway.coupang.com
인증 방식 (공식 문서 기준):
- signed-date: UTC 기준 yyMMddTHHmmssZ, 예: 261210T101500Z
- 서명 대상 문자열: {signed-date}{HTTP_METHOD}{PATH}{QUERY}
  (QUERY가 없으면 빈 문자열)
- signature = HMAC-SHA256(secret_key, 메시지) hex
- Authorization 헤더:
  CEA algorithm=HmacSHA256, access-key={access_key},
  signed-date={signed-date}, signature={signature}

주의:
- 키 유효기간은 180일이다. 만료 14일 전부터 재발급 버튼이 켜진다.
- 키는 업체코드당 1개이며, 연동업체 1곳과 자체개발을 함께 등록할
  수 없다. 자체개발로 등록할 때는 업체명·URL·호출 서버 IP를
  WING에 등록해야 한다.
- 처음 발급한 키는 실제 접근 권한까지 24시간 이상 걸릴 수 있다.
- 모든 쓰기는 기본값 드라이런이다. 실제로 호출하려면
  confirm=True(또는 CLI --confirm)가 필요하다. 드라이런에서는
  네트워크를 호출하지 않고 계획한 요청만 반환한다.
- 아래 경로 상수는 쿠팡 Open API 공식 문서 기준이다. 첫 실호출
  전에 반드시 공식 문서와 대조할 것. 경로가 바뀌었으면 이 파일의
  상수만 고치면 된다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE_URL = "https://api-gateway.coupang.com"

# --- API 경로 (공식 문서 기준, 첫 실호출 전 대조 필요) ---
PATH_CREATE_PRODUCT = (
    "/v2/providers/seller_api/apis/api/v1/marketplace/seller-products"
)
PATH_ORDER_LIST = (
    "/v2/providers/openapi/apis/api/v4/vendors/{vendor_id}/ordersheets"
)
PATH_RETURN_LIST = (
    "/v2/providers/openapi/apis/api/v4/vendors/{vendor_id}/returnRequests"
)


def _order_list_path(vendor_id: str) -> str:
    return PATH_ORDER_LIST.format(
        vendor_id=urllib.parse.quote(str(vendor_id), safe="")
    )


def _return_list_path(vendor_id: str) -> str:
    return PATH_RETURN_LIST.format(
        vendor_id=urllib.parse.quote(str(vendor_id), safe="")
    )


def _product_path(seller_product_id: str) -> str:
    return (
        "/v2/providers/seller_api/apis/api/v1/marketplace/seller-products/"
        + urllib.parse.quote(str(seller_product_id), safe="")
    )


def _invoice_path(shipment_box_id: str) -> str:
    return (
        "/v2/providers/seller_api/apis/api/v1/marketplace/orders/"
        + urllib.parse.quote(str(shipment_box_id), safe="")
        + "/invoices"
    )


class CoupangApiError(RuntimeError):
    """쿠팡 API 호출 실패 (HTTP 오류 포함)."""


class DryRunError(RuntimeError):
    """드라이런 상태에서 실제 쓰기를 시도했을 때 발생한다."""


class CoupangClient:
    """쿠팡 WING Open API 클라이언트. 표준 라이브러리만 사용한다."""

    def __init__(
        self,
        vendor_id: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        base_url: str = BASE_URL,
        timeout: int = 30,
    ) -> None:
        self.vendor_id = vendor_id or os.environ.get("COUPANG_VENDOR_ID", "")
        self.access_key = access_key or os.environ.get("COUPANG_ACCESS_KEY", "")
        self.secret_key = secret_key or os.environ.get("COUPANG_SECRET_KEY", "")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        missing = [
            name
            for name, value in (
                ("COUPANG_VENDOR_ID", self.vendor_id),
                ("COUPANG_ACCESS_KEY", self.access_key),
                ("COUPANG_SECRET_KEY", self.secret_key),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "쿠팡 환경변수 누락: " + ", ".join(missing)
                + " — WING에서 키를 발급받아 환경변수·Secrets에만 둘 것"
            )

    # -- 인증 ---------------------------------------------------------
    def _signed_date(self) -> str:
        return datetime.now(timezone.utc).strftime("%y%m%dT%H%M%SZ")

    def _signature(self, method: str, path: str, query: str, signed_date: str) -> str:
        # 쿠팡 WING 공식 HMAC-SHA256 규격: signed-date + HTTP_METHOD + PATH + QUERY
        message = f"{signed_date}{method}{path}{query}"
        return hmac.new(
            self.secret_key.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _headers(self, method: str, path: str, query: str = "") -> dict:
        signed_date = self._signed_date()
        signature = self._signature(method, path, query, signed_date)
        return {
            "Authorization": (
                "CEA algorithm=HmacSHA256, "
                f"access-key={self.access_key}, "
                f"signed-date={signed_date}, "
                f"signature={signature}"
            ),
            "Content-Type": "application/json;charset=UTF-8",
            "X-EXTENDED-TIMEOUT": "90000",
        }

    # -- 저수준 호출 ---------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        query: dict | None = None,
        body: dict | None = None,
    ) -> dict:
        query_str = ""
        if query:
            query_str = urllib.parse.urlencode(
                {k: v for k, v in query.items() if v is not None}
            )
        url = self.base_url + path
        if query_str:
            url += "?" + query_str
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method=method, headers=self._headers(method, path, query_str)
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            raise CoupangApiError(
                f"쿠팡 API 실패: {method} {path} -> HTTP {e.code}: {detail}"
            ) from e
        except urllib.error.URLError as e:
            raise CoupangApiError(
                f"쿠팡 API 연결 실패: {method} {path}: {e}"
            ) from e

    def _write_plan(self, method: str, path: str, body: dict | None) -> dict:
        """드라이런 계획. 네트워크를 호출하지 않는다."""
        return {
            "dry_run": True,
            "marketplace": "coupang",
            "method": method,
            "url": self.base_url + path,
            "body": body,
        }

    def _require_confirm(self, confirm: bool, action: str) -> None:
        if not confirm:
            raise DryRunError(
                f"드라이런 상태: '{action}'은(는) 실제 호출하지 않았다. "
                "실행하려면 confirm=True(--confirm)를 줄 것."
            )

    # -- 상품 -----------------------------------------------------------
    def create_product(self, payload: dict, confirm: bool = False) -> dict:
        """상품 생성. payload는 쿠팡 상품 등록 스펙(dict) 그대로 전달한다."""
        if not confirm:
            return self._write_plan("POST", PATH_CREATE_PRODUCT, payload)
        self._require_confirm(confirm, "상품 생성")
        return self._request("POST", PATH_CREATE_PRODUCT, body=payload)

    def get_product(self, seller_product_id: str) -> dict:
        """상품 1건 조회 (읽기 — 드라이런과 무관하게 호출한다)."""
        return self._request("GET", _product_path(seller_product_id))

    def update_product(
        self, seller_product_id: str, payload: dict, confirm: bool = False
    ) -> dict:
        """상품 수정."""
        if not confirm:
            return self._write_plan("PUT", _product_path(seller_product_id), payload)
        self._require_confirm(confirm, "상품 수정")
        return self._request("PUT", _product_path(seller_product_id), body=payload)

    def change_price(
        self,
        seller_product_id: str,
        vendor_item_id: str,
        price: int,
        confirm: bool = False,
    ) -> dict:
        """아이템별 가격 변경. price는 원 단위 정수."""
        path = (
            f"{_product_path(seller_product_id)}/items/"
            f"{urllib.parse.quote(str(vendor_item_id), safe='')}"
            f"/prices/{int(price)}"
        )
        if not confirm:
            return self._write_plan("PUT", path, None)
        self._require_confirm(confirm, "가격 변경")
        return self._request("PUT", path)

    def change_quantity(
        self,
        seller_product_id: str,
        vendor_item_id: str,
        quantity: int,
        confirm: bool = False,
    ) -> dict:
        """아이템별 수량 변경."""
        path = (
            f"{_product_path(seller_product_id)}/items/"
            f"{urllib.parse.quote(str(vendor_item_id), safe='')}"
            f"/quantities/{int(quantity)}"
        )
        if not confirm:
            return self._write_plan("PUT", path, None)
        self._require_confirm(confirm, "수량 변경")
        return self._request("PUT", path)

    # -- 주문·배송·반품 -------------------------------------------------
    def list_orders(
        self,
        created_at_from: str,
        created_at_to: str,
        status: str | None = None,
        max_per_page: int = 50,
        next_token: str | None = None,
    ) -> dict:
        """발주서 목록 조회. 날짜는 'YYYY-MM-DD' 형식. 조회 기간은 최대 31일.

        status 예: ACCEPT(결제완료), INSTRUCT(상품준비중),
        DEPARTURE(배송지시), DELIVERING(배송중), FINAL_DELIVERY(배송완료).
        """
        query: dict = {
            "createdAtFrom": created_at_from,
            "createdAtTo": created_at_to,
            "status": status,
            "maxPerPage": str(max_per_page),
            "nextToken": next_token,
        }
        return self._request("GET", _order_list_path(self.vendor_id), query=query)

    def upload_invoice(
        self,
        shipment_box_id: str,
        delivery_company_code: str,
        invoice_number: str,
        confirm: bool = False,
    ) -> dict:
        """송장 업로드 (발송 처리)."""
        body = {
            "deliveryCompanyCode": delivery_company_code,
            "invoiceNumber": invoice_number,
        }
        if not confirm:
            return self._write_plan("POST", _invoice_path(shipment_box_id), body)
        self._require_confirm(confirm, "송장 업로드")
        return self._request("POST", _invoice_path(shipment_box_id), body=body)

    def list_return_requests(
        self, created_at_from: str, created_at_to: str
    ) -> dict:
        """반품·취소 요청 목록 조회."""
        query = {"createdAtFrom": created_at_from, "createdAtTo": created_at_to}
        return self._request("GET", _return_list_path(self.vendor_id), query=query)


def main(argv: list[str] | None = None) -> int:
    """CLI: 기본값은 드라이런. 실제 호출은 --confirm을 줘야 한다."""
    import argparse

    parser = argparse.ArgumentParser(description="쿠팡 WING Open API 클라이언트")
    parser.add_argument("--confirm", action="store_true", help="실제 API 호출 허용")
    parser.add_argument("--ping", action="store_true", help="상품 1건 조회 테스트")
    parser.add_argument("--seller-product-id", default="")
    args = parser.parse_args(argv)

    client = CoupangClient()
    if args.ping and args.seller_product_id:
        if not args.confirm:
            print("[dry-run] 상품 조회를 하지 않았다. --confirm을 주면 조회한다.")
            print("[dry-run] GET", _product_path(args.seller_product_id))
            return 0
        result = client.get_product(args.seller_product_id)
        print(json.dumps(result, ensure_ascii=False)[:1000])
        return 0
    print("[dry-run] 쓸 작업이 없다. --ping --seller-product-id ... 로 테스트할 것.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
