거짓말 데이터 금지

가짜 데이터 금지

작업할때 항상 파이썬 스크립트 있는지 확인

push 는 JARVIS가 무조건 작업하고 성공여부 보고

github 는 JARVIS가 무조건 push 하고 성공여부 보고

반드시 확인하고 보고할것


## 전 팀 공통 지시 — 나만의 스타일북(My style book.) 전면 전환 & 재귀적 자기개선 (2026-12-25, 사용자)

기존 다이소 → Shopify 사업 파이프라인과 워크플로우는 모두 격리(`.github/workflows-quarantined/legacy-daiso-shopify-20261225/`, `archive/legacy-daiso-shopify-20261225/`)되었으며, JARVIS LUNA의 모든 활성 엔진·수집기·대시보드·GitHub Actions는 **나만의 스타일북(`My style book.`)** 완성 및 운영에 전념한다.

    나만의 스타일북(My style book.)을 최고의 개인 맞춤 스타일링 앱으로 완성한다.
    각 팀은 재귀적으로 자기를 개선하고, 자기 영역에서 최고가 된다.

해당 팀은 열하나다.

    1. skin_tone        — 얼굴·피부톤 분석 (Step 2)
    2. beauty_catalog   — 화장품 호수·파우치 DB (Step 3)
    3. body_fit         — 신체 치수·핏 계산 (Step 1, 4)
    4. mannequin_assets — 마네킹·실사 WebP 에셋 무결성 (Step 5)
    5. weather_outfit   — 한국 주요 도시 실시간 날씨·코디 룰 (Step 6)
    6. makeup_style     — 피부톤×의상×TPO 메이크업·립·팬톤 매칭 (Step 7)
    7. accessory_bag    — 악세사리·가방·신발 핀맵 추천 (Step 8)
    8. lookbook_render  — 최종 실사 캐릭 합성·PNG 저장·스타일북 (Step 9)
    9. trend_knowledge  — K-뷰티·패션 뉴스 및 가상피팅/컬러메트리 arXiv 논문 수집
   10. quality_audit    — 거짓/가짜 데이터 0건 및 출처 URL·수집 시각 감사
   11. pwa_sync         — 검증 피드(`data/stylebook/live_feed.json`) ↔ `my-style-book` PWA 연동

### "최고" 를 숫자로 바꾼다

구호는 검사할 수 없다. 다음 세 가지로 바꿔 놓는다.

    1. 어제의 우리 숫자보다 나은가. 남과 비교하지 않는다.
    2. 그 숫자를 사람이 열어볼 수 있는가. 출처 URL 과 UTC 수집 시각이 있는가.
    3. 틀렸을 때 스스로 드러나는가. 조용히 통과하는 것이 가장 나쁘다.

### 재귀적 자기개선 루프

한 번 고치고 끝내는 것이 아니라 매 회차 돌린다.

    ① 잰다      이번 회차 산출물의 건수·빠진 칸·실패 사유를 `data/stylebook/audit_report.json`에 적는다
    ② 가장 약한 고리 하나를 고른다   여러 개를 한 번에 고친다는 말은 안 고치겠다는 뜻이다
    ③ 고친다     고치기 전 숫자와 고친 뒤 숫자를 둘 다 남긴다

### 핵심 실행 스크립트

    python3 -m stylebook_engine.run_pipeline --root .
    python3 -m unittest discover -s tests -p "test_stylebook_*.py" -v
