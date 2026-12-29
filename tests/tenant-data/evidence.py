"""Validate synthetic business values and render WBS tables without saving raw responses."""

import json
import re
import sys
from pathlib import Path

import browser
import station
from admin import VERSIONS as ADMIN_VERSIONS
from fixtures import AUTH, BACKEND, WEB, check_rows, expected, require

HANDOFF = [
    "2027-01-07~08 관리자 웹·Account와 시험 계정 및 지역 접근 제한 재확인",
    "2027-01-14 인프라·백엔드와 실환경 서비스 연동 및 다중 웹 인스턴스 확인",
    "2027-01-15 Tenant·Station·관리자 웹과 신규 지역 등록 및 격리 확인",
]


def validate_cycle(mode, index, row):
    fields = {"baseline", "changed", "versions", "api", "index", "db"}
    if mode == "admin":
        fields.update(("priorLoggedOut", "browser"))
    require(set(row) == fields and type(row["index"]) is int and row["index"] == index
            and re.fullmatch("[0-9a-f]{64}", row["db"]), "missing generation evidence")
    check_rows(row["baseline"], mode)
    if index < 3:
        check_rows(row["changed"], mode, changed=True)
    else:
        require(row["changed"] is None, "last generation must remain restored")
    if mode == "admin":
        require(row["priorLoggedOut"] is (True if index else None), "old tab still active")
        require(row["versions"] == ADMIN_VERSIONS and row["api"] == ["001", "002"], "admin evidence")
        if index == 0:
            browser.validate_rows(row["browser"])
        else:
            require(row["browser"] == [], "duplicate browser suite")
    else:
        require(row["versions"] == station.VERSIONS and row["api"] == station.API, "station evidence")


def verify(report):
    require(set(report) == {"mode", "cleaned", "error", "project", "cycles", "backend", "web", "auth"},
            "unexpected report fields")
    mode = report["mode"]
    require(mode in ("station", "admin") and report["cleaned"] is True and report["error"] is None
            and re.fullmatch("td-[a-f0-9]{24}", report["project"]), "failed or incomplete run")
    require(report["backend"] == BACKEND and report["web"] == (WEB if mode == "admin" else None)
            and report["auth"] == (AUTH if mode == "admin" else None), "source mismatch")
    cycles = report["cycles"]
    require(isinstance(cycles, list) and len(cycles) == 4 and len({item["db"] for item in cycles}) == 4,
            "four fresh databases required")
    for i, row in enumerate(cycles):
        validate_cycle(mode, i, row)


def history_table(history):
    lines = ["", "### C · 이동별 ownTenant 검사", "",
             "| 구간 | 화면 | 저장소 | pageshow.persisted | 요청 | 응답 | 응답별 결과 | 미발생 사유 |",
             "|---|---|---|---|---:|---:|---|---|"]
    for step, label in (("back", "뒤로가기"), ("forward", "앞으로가기"), ("direct", "직접 진입")):
        if step not in history:
            lines.append(f"| {label} | 미실행 | 미실행 | — | — | — | — | — |")
            continue
        item = history[step]
        checks = [f"#{entry['index']} {entry['status']} " + entry.get("api", entry.get("reason", ""))
                  for entry in item["results"]]
        lines.append(f"| {label} | {item['screen']} | {item['storage']} | {item['persisted']} | "
                     f"{item['requests']} | {item['responses']} | {' / '.join(checks) or '—'} | "
                     f"{item['noRequest'] or '—'} |")
    return lines


def markdown(report):
    mode = report["mode"]
    lines = [f"# {mode} · {report['project']}", "", f"Backend `{report['backend']}`"]
    if mode == "admin":
        lines += [f"Admin `{report['web']}` · Auth `{report['auth']}`", "",
                  "## 4.3.1.3.6 화면과 응답 비교표", "",
                  "| ID | 이전 | 신규 | 역할 | 화면 | API | 기대 | 화면 결과 | 응답 결과 | 잔류 | 방식 | 판정 | 사유 |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        if report["cycles"] and report["error"] != "incomplete evidence":
            rows = report["cycles"][0]["browser"]
            for row in rows:
                lines.append("| {id} | {previous} | {current} | {role} | {screen} | {api} | {expected} | "
                             "{actualScreen} | {actualApi} | {residue} | {method} | {status} | {reason} |".format(**row))
            lines += ["", f"BFCache 복귀 관측 {rows[2]['bfcache']} · 실제 지연 응답 {rows[3]['delivery']}"]
            lines.extend(history_table(rows[2]["history"]))
        else:
            for case, (old, new) in browser.SCENARIOS.items():
                lines.append(f"| {case} | {old} | {new} | TENANT_GENERAL | {browser.DETAIL} | ownTenant | "
                             f"{new} 상세만 표시 | 미확인 | 미확인 | 미확인 | REAL | 미완료 | "
                             f"{report['error'] or '증빙 누락'} |")
            if "historyFailure" in report:
                lines.extend(history_table(report["historyFailure"]))
    lines += ["", "## 4.3.1.3.7 합성 데이터 초기화", "",
              f"실행 명령 `TENANT_DATA_ENV=local-test tests/tenant-data/run.sh --{mode}` (소스 경로 설정 후)", "",
              ("관리자 계정과 지자체를 기존 인증 seed로 생성한 뒤 지역별 이름과 코드를 부여한다."
               if mode == "admin" else "Station seed SQL과 Redis 지역 상태로 두 지역의 시험소와 재고를 생성한다."), "",
              "이 실행의 앱과 DB·Redis·Kafka 컨테이너만 교체한다. 최초 0회차 이후 세 번 복원한다.", "",
              f"복원 기대값 `{expected(mode)}`", "",
              "실행 소유권 확인 → 전용 서비스 교체 → Flyway → 빈 상태 확인 → 재생성 → 두 지역 API 대조", "",
              "| 회차 | 기대 | 실제 기준값 | 서울 변경 후 | API 확인 | 이전 탭 종료 |",
              "|---|---|---|---|---|---|"]
    for c in report["cycles"]:
        lines.append(f'| {c["index"]} | 최초 기준 동일 | {c["baseline"]} | {c["changed"] or "복원 유지"} | '
                     f'{len(c["api"])} | {c.get("priorLoggedOut") or "해당 없음"} |')
    lines += ["", "## 인계 목록 (일정과 담당은 협의 필요)", "",
              "- 관리자 웹 대여소 업무 화면 연결 및 운영 외부 인증은 이번 시험 범위 밖이다.",
              *["- " + entry for entry in HANDOFF],
              "", f'정리 {report["cleaned"]} · {report["error"] or "PASS"}']
    return "\n".join(lines) + "\n"


def save(output, report):
    if not report["error"]:
        try:
            verify(report)
        except (ValueError, TypeError, KeyError):
            report["error"] = "incomplete evidence"
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    (output / "summary.md").write_text(markdown(report))


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text())
    verify(data)
    print(markdown(data), end="")
