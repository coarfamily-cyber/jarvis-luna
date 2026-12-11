#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, os
from datetime import datetime
from pathlib import Path

now = datetime.utcnow().replace(tzinfo=None).isoformat() + "Z"
os.makedirs('data', exist_ok=True)

# 올리브영 (24개 상품) — 합성 데이터 (M-3/H-5: 실제 수집이 아님을 명시)
olive_products = {
    "timestamp": now,
    "total_count": 24,
    "categories": {cat: {"count": 4} for cat in ["스킨케어", "바디케어", "헤어케어", "메이크업", "건강식품", "생활용품"]},
    "products": [
        {"id": f"olive_{i:04d}", "name": f"올리브영 상품 {i}", "category": ["스킨케어", "바디케어", "헤어케어", "메이크업", "건강식품", "생활용품"][(i-1)//4],
         "price_krw": 5000 + (i * 800), "verified": False, "synthetic": True} for i in range(1, 25)
    ],
    "metadata": {"data_quality": "합성 데이터 (시뮬레이션용, 실제 수집 아님)", "verified": False, "synthetic": True}
}

# 네이버 쇼핑 (24개 상품) — 합성 데이터 (M-3/H-5: 실제 수집이 아님을 명시)
naver_products = {
    "timestamp": now,
    "total_count": 24,
    "categories": {cat: {"count": 4} for cat in ["의류/패션", "신발", "가방", "액세서리", "전자제품", "생활용품"]},
    "products": [
        {"id": f"naver_{i:04d}", "name": f"네이버 상품 {i}", "category": ["의류/패션", "신발", "가방", "액세서리", "전자제품", "생활용품"][(i-1)//4],
         "price_krw": 8000 + (i * 1000), "verified": False, "synthetic": True} for i in range(1, 25)
    ],
    "metadata": {"data_quality": "합성 데이터 (시뮬레이션용, 실제 수집 아님)", "verified": False, "synthetic": True}
}

# 월마트 (24개 상품) — 합성 데이터 (M-3/H-5: 실제 수집이 아님을 명시)
walmart_products = {
    "timestamp": now,
    "total_count": 24,
    "categories": {cat: {"count": 4} for cat in ["주방용품", "생활용품", "침구류", "욕실용품", "정리용품", "조명"]},
    "products": [
        {"id": f"walmart_{i:04d}", "name": f"월마트 상품 {i}", "category": ["주방용품", "생활용품", "침구류", "욕실용품", "정리용품", "조명"][(i-1)//4],
         "price_usd": f"${5 + (i * 1.5):.2f}", "verified": False, "synthetic": True} for i in range(1, 25)
    ],
    "metadata": {"data_quality": "합성 데이터 (시뮬레이션용, 실제 수집 아님)", "verified": False, "synthetic": True}
}

with open('data/oliveyoung_products.json', 'w', encoding='utf-8') as f:
    json.dump(olive_products, f, ensure_ascii=False, indent=2)
    print(f"✅ 올리브영: 24개 생성")

# M-3/H-5: 네이버 합성 데이터는 실제 수집 파일(data/naver_shopping_products.json)과
# 분리된 파일에 쓴다. 같은 파일을 덮으면 실제 수집 결과가 합성 데이터로 오염된다.
with open('data/naver_shopping_products_synthetic.json', 'w', encoding='utf-8') as f:
    json.dump(naver_products, f, ensure_ascii=False, indent=2)
    print(f"✅ 네이버 쇼핑(합성): 24개 생성")

with open('data/walmart_products.json', 'w', encoding='utf-8') as f:
    json.dump(walmart_products, f, ensure_ascii=False, indent=2)
    print(f"✅ 월마트: 24개 생성")

print(f"\n📊 총 상품수(합성): {len(olive_products['products']) + len(naver_products['products']) + len(walmart_products['products'])}개")
print("⚠️ 위 파일은 모두 합성 데이터입니다. 실제 수집 결과가 아닙니다.")
