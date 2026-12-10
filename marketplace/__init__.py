"""쿠팡·토스쇼핑 드랍쉬핑 연동 패키지.

정적 분석 + 문법 확인만 한 준비용 코드다. 네트워크 호출·라이브 API
호출·자동화 실행은 하지 않았다.

- coupang_client: 쿠팡 WING Open API 클라이언트 (HMAC 인증)
- toss_client: 토스쇼핑 Direct API 클라이언트
- dropship: 드랍쉬핑 주문 상태 머신 + 마진 계산
- product_selection: 제품 선별 (실제 수집 데이터 + 규칙 파일)
- supplier: 공급처 어댑터 (수동 주문서 / API 스텁)
- pipeline: 선별 → 등록 → 주문 → 재고 → 공급처 → 송장 → 정산 오케스트레이터
- market_research: 시장 리서치·경쟁력 검토 (공개 검색 best-effort, 모르면 unknown)

공통 규칙:
- API 키·판매자 ID·IP는 환경변수나 GitHub Secrets에서만 읽는다.
  코드·문서·커밋에 값을 적지 않는다.
- 모든 쓰기(상품 등록·송장 전송 등)는 기본값 드라이런이다.
  실제로 호출하려면 --confirm 플래그가 필요하다.
- 드라이런에서는 네트워크를 일절 호출하지 않는다.

지연 임포트(PEP 562)를 쓴다. `python -m marketplace.dropship`처럼
모듈을 직접 실행할 때 패키지 __init__이 서브모듈을 미리 가져오면
경고가 나기 때문이다.
"""

__all__ = [
    "CoupangClient",
    "CoupangApiError",
    "DryRunError",
    "TossShoppingClient",
    "TossApiError",
    "DropshipOrder",
    "OrderStatus",
    "calc_margin",
    "fee_for",
    "select_products",
    "load_rules",
    "load_candidate_pool",
    "load_demand_scores",
    "load_excluded_products",
    "SupplierOrder",
    "ManualSupplier",
    "ApiSupplier",
    "load_supply_prices",
    "get_supplier",
    "run_pipeline",
    "PipelineConfig",
    "research_products",
    "research_product",
    "write_research_report",
    "MockSearchBackend",
    "SearchUnavailableError",
]

_LAZY = {
    "CoupangClient": (".coupang_client", "CoupangClient"),
    "CoupangApiError": (".coupang_client", "CoupangApiError"),
    "DryRunError": (".coupang_client", "DryRunError"),
    "TossShoppingClient": (".toss_client", "TossShoppingClient"),
    "TossApiError": (".toss_client", "TossApiError"),
    "DropshipOrder": (".dropship", "DropshipOrder"),
    "OrderStatus": (".dropship", "OrderStatus"),
    "calc_margin": (".dropship", "calc_margin"),
    "fee_for": (".dropship", "fee_for"),
    "select_products": (".product_selection", "select_products"),
    "load_rules": (".product_selection", "load_rules"),
    "load_candidate_pool": (".product_selection", "load_candidate_pool"),
    "load_demand_scores": (".product_selection", "load_demand_scores"),
    "load_excluded_products": (".product_selection", "load_excluded_products"),
    "SupplierOrder": (".supplier", "SupplierOrder"),
    "ManualSupplier": (".supplier", "ManualSupplier"),
    "ApiSupplier": (".supplier", "ApiSupplier"),
    "load_supply_prices": (".supplier", "load_supply_prices"),
    "get_supplier": (".supplier", "get_supplier"),
    "run_pipeline": (".pipeline", "run_pipeline"),
    "PipelineConfig": (".pipeline", "PipelineConfig"),
    "research_products": (".market_research", "research_products"),
    "research_product": (".market_research", "research_product"),
    "write_research_report": (".market_research", "write_research_report"),
    "MockSearchBackend": (".market_research", "MockSearchBackend"),
    "SearchUnavailableError": (".market_research", "SearchUnavailableError"),
}


def __getattr__(name: str):
    if name not in _LAZY:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr = _LAZY[name]
    import importlib

    module = importlib.import_module(module_name, __package__)
    value = getattr(module, attr)
    globals()[name] = value
    return value


def __dir__():
    return sorted(list(globals().keys()) + list(_LAZY.keys()))
