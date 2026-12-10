"""토스쇼핑 Direct API 클라이언트 (드랍쉬핑용, 준비 단계).

인증: Direct API 키(Client ID·Secret)를 환경변수에서만 읽는다.
코드·문서·커밋에 값을 적지 않는다.

필수 환경변수:
- TOSS_SHOPPING_CLIENT_ID     : 토스쇼핑 직연동 Client ID
- TOSS_SHOPPING_CLIENT_SECRET : 토스쇼핑 직연동 Client Secret

선택 환경변수:
- TOSS_SHOPPING_API_BASE : API 기본 주소. 기본값은 아래 DEFAULT_BASE_URL.
  **첫 실호출 전에 반드시 토스쇼핑 파트너스 공식 문서에서 기본
  주소와 인증 방식을 대조할 것.** 이 파일의 인증 헤더(_auth_headers)
  와 경로 상수만 고치면 되게 한 곳에 모아 두었다.

사전 조건 (토스쇼핑 판매자센터 기준):
- 토스쇼핑 판매자 계정이 있어야 하고, 토스페이 청약을 마쳐야
  Direct API 키 발급 버튼이 켜진다.
- 토스페이먼츠 결제 키는 쓸 수 없다. 토스쇼핑 Direct API 키가
  따로 필요하다. Direct API 키는 하나만 발급된다.
- 호출 서버 IP를 토스쇼핑 파트너스의 API 허용 IP에 등록해야 한다.
  서버가 옮겨지면 다시 등록해야 한다.
- 수수료: 결제수수료 + 상품판매수수료 8%(VAT 별도). 정산: 영업일
  기준 D+2. (공식·안내 기준이며 계약에 따라 다를 수 있다)
- 상품 대량 등록은 엑셀도 가능하다(파일당 10,000행). API가 막히면
  엑셀 경로가 대안이다.

주의:
- 모든 쓰기는 기본값 드라이런이다. 실제로 호출하려면
  confirm=True(또는 CLI --confirm)가 필요하다. 드라이런에서는
  네트워크를 호출하지 않고 계획한 요청만 반환한다.
- 아래 경로·인증 방식은 공식 문서 대조 전이라 "검증 전" 상태다.
  첫 실호출은 상품 1건·주문 1건으로 테스트하고, 응답을 기록할 것.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request

# TODO(verify): 첫 실호출 전 토스쇼핑 파트너스 공식 문서에서 기본
# 주소와 인증 방식을 확인하고, 다르면 이 상수만 고칠 것.
DEFAULT_BASE_URL = "https://api.tossshopping.com"

# --- API 경로 (검증 전 — 첫 실호출 전 공식 문서 대조 필요) ---
PATH_CREATE_PRODUCT = "/v1/products"
PATH_ORDER_LIST = "/v1/orders"
PATH_SETTLEMENT_LIST = "/v1/settlements"


def _invoice_path(order_id: str) -> str:
    return "/v1/orders/" + urllib.parse.quote(str(order_id), safe="") + "/invoice"


class TossApiError(RuntimeError):
    """토스쇼핑 API 호출 실패 (HTTP 오류 포함)."""


class DryRunError(RuntimeError):
    """드라이런 상태에서 실제 쓰기를 시도했을 때 발생한다."""


class TossShoppingClient:
    """토스쇼핑 Direct API 클라이언트. 표준 라이브러리만 사용한다."""

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        base_url: str | None = None,
        timeout: int = 30,
    ) -> None:
        self.client_id = client_id or os.environ.get("TOSS_SHOPPING_CLIENT_ID", "")
        self.client_secret = client_secret or os.environ.get(
            "TOSS_SHOPPING_CLIENT_SECRET", ""
        )
        self.base_url = (base_url or os.environ.get("TOSS_SHOPPING_API_BASE")
                         or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        missing = [
            name
            for name, value in (
                ("TOSS_SHOPPING_CLIENT_ID", self.client_id),
                ("TOSS_SHOPPING_CLIENT_SECRET", self.client_secret),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "토스쇼핑 환경변수 누락: " + ", ".join(missing)
                + " — 파트너스에서 Direct API 키를 발급받아 환경변수·Secrets에만 둘 것"
            )

    # -- 인증 -----------------------------------------------------------
    # TODO(verify): 인증 방식(Basic vs Bearer 토큰 발급)을 공식 문서로
    # 확인하고, 다르면 이 메서드만 고칠 것. 키 값은 절대 로그에 찍지 않는다.
    def _auth_headers(self) -> dict:
        token = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode("utf-8")
        ).decode("ascii")
        return {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json;charset=UTF-8",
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
            url, data=data, method=method, headers=self._auth_headers()
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            raise TossApiError(
                f"토스쇼핑 API 실패: {method} {path} -> HTTP {e.code}: {detail}"
            ) from e
        except urllib.error.URLError as e:
            raise TossApiError(
                f"토스쇼핑 API 연결 실패: {method} {path}: {e}"
            ) from e

    def _write_plan(self, method: str, path: str, body: dict | None) -> dict:
        """드라이런 계획. 네트워크를 호출하지 않는다."""
        return {
            "dry_run": True,
            "marketplace": "toss_shopping",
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
        """상품 등록. payload는 토스쇼핑 상품 등록 스펙(dict) 그대로 전달한다."""
        if not confirm:
            return self._write_plan("POST", PATH_CREATE_PRODUCT, payload)
        self._require_confirm(confirm, "상품 등록")
        return self._request("POST", PATH_CREATE_PRODUCT, body=payload)

    def get_product(self, product_id: str) -> dict:
        """상품 1건 조회 (읽기 — 드라이런과 무관하게 호출한다)."""
        path = "/v1/products/" + urllib.parse.quote(str(product_id), safe="")
        return self._request("GET", path)

    # -- 주문·배송·정산 -------------------------------------------------
    def list_orders(
        self,
        created_at_from: str | None = None,
        created_at_to: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 50,
    ) -> dict:
        """주문 수집. 날짜는 'YYYY-MM-DD' 형식(공식 스펙에 맞게 조정할 것)."""
        query: dict = {
            "createdAtFrom": created_at_from,
            "createdAtTo": created_at_to,
            "status": status,
            "page": str(page),
            "size": str(size),
        }
        return self._request("GET", PATH_ORDER_LIST, query=query)

    def upload_invoice(
        self,
        order_id: str,
        delivery_company_code: str,
        invoice_number: str,
        confirm: bool = False,
    ) -> dict:
        """송장 전송 (발송 처리)."""
        body = {
            "deliveryCompanyCode": delivery_company_code,
            "invoiceNumber": invoice_number,
        }
        if not confirm:
            return self._write_plan("POST", _invoice_path(order_id), body)
        self._require_confirm(confirm, "송장 전송")
        return self._request("POST", _invoice_path(order_id), body=body)

    def list_settlements(
        self, date_from: str | None = None, date_to: str | None = None
    ) -> dict:
        """정산 조회. 날짜는 'YYYY-MM-DD' 형식."""
        query: dict = {"dateFrom": date_from, "dateTo": date_to}
        return self._request("GET", PATH_SETTLEMENT_LIST, query=query)


def main(argv: list[str] | None = None) -> int:
    """CLI: 기본값은 드라이런. 실제 호출은 --confirm을 줘야 한다."""
    import argparse

    parser = argparse.ArgumentParser(description="토스쇼핑 Direct API 클라이언트")
    parser.add_argument("--confirm", action="store_true", help="실제 API 호출 허용")
    parser.add_argument("--ping", action="store_true", help="주문 목록 조회 테스트")
    args = parser.parse_args(argv)

    client = TossShoppingClient()
    if args.ping:
        if not args.confirm:
            print("[dry-run] 주문 조회를 하지 않았다. --confirm을 주면 조회한다.")
            print("[dry-run] GET", PATH_ORDER_LIST)
            return 0
        result = client.list_orders()
        print(json.dumps(result, ensure_ascii=False)[:1000])
        return 0
    print("[dry-run] 쓸 작업이 없다. --ping 으로 테스트할 것.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
