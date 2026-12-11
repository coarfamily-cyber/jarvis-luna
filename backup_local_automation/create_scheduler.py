#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🤖 JARVIS 자동화 스케줄러
로컬 머신에서 모든 자동화 작업 관리
매 10분마다 다이소 상품 발굴
"""
try:
    import schedule
except ImportError:
    # C-3: schedule 미설치 시 임포트 단계에서 죽지 않고,
    # start()에서 --enable 게이트와 함께 명확한 메시지로 종료한다.
    schedule = None
import time
import subprocess
import os
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# UTF-8 콘솔 출력 설정 (Windows에서 이모지 지원)
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')


class JARVISScheduler:
    """JARVIS 자동화 스케줄러"""

    def __init__(self):
        self.base_dir = Path(__file__).parent
        self.log_file = self.base_dir / "data" / "scheduler_log.json"
        self.is_running = False
        self._server_proc = None  # C-3: 재시작 시 종료할 서버 프로세스 핸들 (PID 기반)

    def run_daiso_discovery(self):
        """다이소 상품 발굴 실행"""
        discovery_script = self.base_dir / "daiso_product_discovery.py"
        if not discovery_script.exists():
            # C-3: 저장소에 없는 스크립트를 10분마다 실행 시도하지 않는다.
            print(f"❌ 다이소 발굴 스크립트 없음: {discovery_script} (실행 중단)")
            self.log_event("daiso_discovery", "error", f"missing script: {discovery_script}")
            return
        try:
            print(f"\n[{datetime.now(timezone.utc).isoformat()}] 🛍️ 다이소 상품 발굴 시작...")
            result = subprocess.run(
                ["python", str(self.base_dir / "daiso_product_discovery.py")],
                cwd=str(self.base_dir),
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='ignore',
                timeout=60
            )
            if result.returncode == 0:
                print("✅ 다이소 발굴 완료")
                self.log_event("daiso_discovery", "success")
            else:
                print(f"❌ 다이소 발굴 실패: {result.stderr}")
                self.log_event("daiso_discovery", "failed", result.stderr)
        except Exception as e:
            print(f"❌ 다이소 발굴 오류: {e}")
            self.log_event("daiso_discovery", "error", str(e))

    def check_obsidian_server(self):
        """JARVIS API 서버 상태 확인 (포트 5000)"""
        try:
            import requests
            response = requests.get("http://localhost:5000/health", timeout=5)
            if response.status_code == 200:
                print(f"[{datetime.now(timezone.utc).isoformat()}] ✅ JARVIS API 서버 정상")
                self.log_event("obsidian_check", "online")
            else:
                print(f"⚠️ JARVIS API 서버 응답 비정상 ({response.status_code})")
                self.log_event("obsidian_check", "offline")
                self.restart_obsidian_server()
        except Exception as e:
            print(f"⚠️ JARVIS API 서버 다운 감지, 재시작 시도...")
            self.log_event("obsidian_check", "down", str(e))
            self.restart_obsidian_server()

    def _stop_recorded_server(self):
        """기록된 서버 프로세스만 종료한다 (전체 python.exe 종료 금지).

        종료 대상은 이 스케줄러가 직접 띄운 프로세스 핸들, 또는 시작 시
        기록한 pid 파일의 PID뿐이다. 기록이 없으면 아무것도 죽이지 않는다.
        """
        proc = getattr(self, "_server_proc", None)
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        proc.kill()
            except Exception:
                pass
            self._server_proc = None

        pid = None
        try:
            pid_file = self.base_dir / "data" / "api_server.pid"
            if pid_file.exists():
                pid = int(pid_file.read_text(encoding="utf-8").strip())
        except Exception:
            pid = None
        if pid:
            try:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/F", "/PID", str(pid)],
                        capture_output=True, check=False,
                    )
                else:
                    os.kill(pid, 15)
            except Exception:
                pass

    def restart_obsidian_server(self):
        """JARVIS API 서버 재시작"""
        api_script = self.base_dir / "api_server.py"
        if not api_script.exists():
            # C-3: 저장소에 없는 서버를 재시작 시도하지 않는다.
            print(f"❌ API 서버 스크립트 없음: {api_script} (재시작 중단)")
            self.log_event("obsidian_restart", "error", f"missing script: {api_script}")
            return
        try:
            print("🔄 JARVIS API 서버 재시작 중...")
            self._stop_recorded_server()
            time.sleep(2)

            self._server_proc = subprocess.Popen(
                ["python", str(api_script)],
                cwd=str(self.base_dir),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                (self.base_dir / "data" / "api_server.pid").write_text(
                    str(self._server_proc.pid), encoding="utf-8"
                )
            except Exception:
                pass
            time.sleep(3)
            print("✅ JARVIS API 서버 재시작 완료")
            self.log_event("obsidian_restart", "success")
        except Exception as e:
            print(f"❌ JARVIS API 서버 재시작 실패: {e}")
            self.log_event("obsidian_restart", "failed", str(e))

    def log_event(self, event_type, status, details=""):
        """이벤트 로그"""
        try:
            log_data = {
                "timestamp": datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                "event_type": event_type,
                "status": status,
                "details": details
            }

            if self.log_file.exists():
                with open(self.log_file, 'r', encoding='utf-8') as f:
                    logs = json.load(f)
            else:
                logs = {"events": []}

            logs["events"].append(log_data)

            if len(logs["events"]) > 1000:
                logs["events"] = logs["events"][-1000:]

            # C-3: data/ 디렉터리가 없으면 로그 쓰기부터 실패하므로 미리 만든다.
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_file, 'w', encoding='utf-8') as f:
                json.dump(logs, f, ensure_ascii=False, indent=2)

            # C-3: push_to_github()를 매 이벤트마다 부르지 않는다.
            # 푸시는 명시적으로 push_to_github()를 호출할 때만 한다.
        except Exception as e:
            print(f"로그 저장 오류: {e}")

    def push_to_github(self):
        """GitHub에 데이터 자동 푸시"""
        try:
            os.chdir(str(self.base_dir))
            os.system("git add data/daiso_products.json data/scheduler_log.json index.html 2>nul")
            timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            os.system(f'git commit -m "🤖 JARVIS 자동화: 다이소 상품 발굴 + 실시간 데이터 (매 10분, {timestamp})" 2>nul')
            result = os.system("git push origin main 2>nul")
            if result == 0:
                print("✅ GitHub 푸시 완료")
            else:
                print("⚠️ GitHub 푸시 실패 (오프라인 또는 인증 문제)")
        except Exception as e:
            print(f"GitHub 푸시 오류: {e}")

    def start(self):
        """스케줄러 시작"""
        # C-3: 검증 전에는 실행하지 않는다. 명시적 --enable 플래그가 필요하다.
        if schedule is None:
            raise SystemExit("schedule 미설치: pip install schedule 후 --enable 으로 실행")
        if "--enable" not in sys.argv:
            raise SystemExit("자동화 비활성화 상태: 검증 전에는 실행하지 않음 (--enable 필요)")
        print("\n" + "=" * 60)
        print("🤖 JARVIS 자동화 스케줄러 시작")
        print("=" * 60)

        schedule.every(10).minutes.do(self.run_daiso_discovery)
        schedule.every(15).minutes.do(self.check_obsidian_server)

        print(f"✅ 매 10분마다: 다이소 상품 발굴")
        print(f"✅ 매 15분마다: JARVIS API 서버 모니터링 (포트 5000)")
        print(f"✅ 시작 시간: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print("=" * 60 + "\n")

        self.is_running = True

        print("🚀 초기 작업 실행...")
        self.run_daiso_discovery()
        self.check_obsidian_server()

        while self.is_running:
            try:
                schedule.run_pending()
                time.sleep(60)
            except KeyboardInterrupt:
                print("\n\n🛑 스케줄러 중지됨")
                self.is_running = False
            except Exception as e:
                print(f"❌ 스케줄러 오류: {e}")
                time.sleep(60)


if __name__ == "__main__":
    # C-3: pip 자동 설치 시도를 하지 않는다. schedule 미설치 시
    # start()가 명확한 메시지로 종료한다.
    scheduler = JARVISScheduler()
    scheduler.start()