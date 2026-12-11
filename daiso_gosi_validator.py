"""
daiso_gosi_validator.py - FULL FILE
필수 4항목 검증 -> gosi_ok 자동 판정
"""
import json
import os
from pathlib import Path

DATA_PATH = Path("data/daiso_real/daiso_gosi.json")
REQUIRED = ["ingredients", "volume", "maker", "origin"]

def validate_gosi_file():
    if not DATA_PATH.exists():
        print(f"❌ 파일 없음: {DATA_PATH}")
        return
    
    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"❌ 파일 읽기 실패: {DATA_PATH}: {e}")
        return
    if not isinstance(data, dict):
        print(f"❌ 데이터 구조 오류: {DATA_PATH} (dict 아님)")
        return
    items = data.get("items", {})
    if not isinstance(items, dict):
        print(f"❌ 데이터 구조 오류: {DATA_PATH} (items가 dict 아님)")
        return
    
    ok_count = 0
    for pid, info in items.items():
        gosi_ok = all(info.get(k) and str(info.get(k)).strip() != "" for k in REQUIRED)
        info["gosi_ok"] = gosi_ok
        if gosi_ok:
            ok_count += 1
        else:
            missing = [k for k in REQUIRED if not info.get(k) or not str(info.get(k)).strip()]
            print(f"⚠️ {pid} {info.get('name')} - 누락: {missing}")
    
    data["gosi_ok_count"] = ok_count
    data["total_count"] = len(items)
    # 원본 제자리 덮어쓰기 금지: 임시 파일에 쓰고 os.replace로 원자적으로 교체한다.
    tmp_path = DATA_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, DATA_PATH)
    print(f"✅ 검증 완료: {ok_count}/{len(items)} gosi_ok=true")
    return data

if __name__ == "__main__":
    validate_gosi_file()
