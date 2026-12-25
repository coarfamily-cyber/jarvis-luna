# JARVIS LUNA — My style book. Engine

**나만의 스타일북(`My style book.`) 전용 자동화·실데이터 엔진 & 운영 대시보드**

> 기존 다이소 → Shopify 커머스 파이프라인은 `.github/workflows-quarantined/legacy-daiso-shopify-20261225/` 및 `archive/legacy-daiso-shopify-20261225/`로 격리되었으며, JARVIS LUNA 전체가 **My style book.** 9단계 스타일링 PWA를 지원하는 전용 백엔드·지식수집·검증·운영 플랫폼으로 전환되었습니다.

## Live URLs
- **JARVIS LUNA StyleBook 운영 대시보드**: https://coarfamily-cyber.github.io/jarvis-luna/
- **실시간 검증 JSON 피드 (PWA 연동)**: https://coarfamily-cyber.github.io/jarvis-luna/data/stylebook/live_feed.json
- **My style book. PWA 앱**: https://coarfamily-cyber.github.io/my-style-book/

## 아키텍처
```
[JARVIS LUNA (coarfamily-cyber/jarvis-luna)]
  ├── stylebook_engine/
  │   ├── collect_style_knowledge.py   # 실시간 한국 5대 도시 기상(Open-Meteo) + K-뷰티/패션 RSS + arXiv 가상피팅 논문 수집
  │   ├── catalog_validator.py         # 17~25호 톤 규칙, 신체 핏 공식, WebP 실사 에셋 무결성, 출처/시각 검증
  │   ├── build_stylebook_feed.py      # 11개 팀 상태 + PWA 연동용 live_feed.json + 감사 리포트 생성
  │   └── run_pipeline.py              # 단일 진입점 오케스트레이터 (실패 시 숨기지 않고 명시 보고)
  ├── data/stylebook/
  │   ├── live_feed.json               # my-style-book PWA가 실시간 로드하는 검증 피드
  │   ├── weather_rules.json           # 서울·인천·부산·대구·제주 실시간 기온/강수 기반 코디·신발·소재 룰
  │   ├── beauty_trends.json           # 출처 URL + UTC 시각 포함 K-뷰티·화장품 호수 트렌드
  │   ├── fashion_trends.json          # 출처 URL + UTC 시각 포함 패션·코디 뉴스 & 가상피팅/컬러메트리 논문
  │   ├── teams_status.json            # 11개 스타일북 팀 계측 지표 & 가장 약한 고리(재귀 자기개선)
  │   └── audit_report.json            # 거짓/가짜 데이터 0건 무결성 감사 결과
  ├── index.html / dashboard.html      # JARVIS LUNA StyleBook Command Center (실제 JSON만 표시)
  └── .github/workflows/
      ├── stylebook-engine-sync.yml    # 6시간 주기 실데이터 수집·검증·커밋 + GitHub Pages 자동 배포
      └── stylebook-offline-ci.yml     # 오프라인(소켓 차단) 단위 테스트 & 워크플로우 격리 정책 검증
```

## 11개 스타일북 전문 팀
| # | 팀 ID | 담당 영역 | 연계 스텝 |
|---|------|----------|----------|
| 1 | `skin_tone` | 얼굴 사진 픽셀 기반 피부 톤·언더톤 분석 | Step 2 |
| 2 | `beauty_catalog` | 17~25호 베이스·립·블러셔·아이 카탈로그 검증 | Step 3 |
| 3 | `body_fit` | 성별·신체 치수 기반 사이즈·비율 스케일 계산 | Step 1, 4 |
| 4 | `mannequin_assets` | 남여 마네킹·착장·화장·소품 WebP 에셋 무결성 | Step 5 |
| 5 | `weather_outfit` | 한국 5대 도시 실시간 기상 → 아우터/소재/신발 룰 | Step 6 |
| 6 | `makeup_style` | 피부톤 × 의상 컬러 × TPO 6단계 메이크업·팬톤 매칭 | Step 7 |
| 7 | `accessory_bag` | 날씨·TPO별 가방·신발·악세사리 핀맵 추천 | Step 8 |
| 8 | `lookbook_render` | 최종 실사 캐릭터 합성·PNG 카드·스타일북 저장 | Step 9 |
| 9 | `trend_knowledge` | K-뷰티/패션 뉴스 + arXiv 가상피팅·컬러메트리 논문 수집 | 전체 |
| 10 | `quality_audit` | 거짓/가짜 데이터 0건·출처 URL·UTC 시각 감사 | 전체 |
| 11 | `pwa_sync` | `live_feed.json` 생성 및 `my-style-book` PWA 동기화 | 전체 |

## 실행 및 검증
```bash
# 1) 오프라인 단위 테스트 (외부 네트워크 없이 로직·불변식 검증)
python3 -m unittest discover -s tests -p "test_stylebook_*.py" -v

# 2) 실데이터 수집 + 검증 + 피드 생성 파이프라인 실행
python3 -m stylebook_engine.run_pipeline --root . --pwa-dir ../my-style-book
```
