# Event Collector

테크 행사, 스터디, 프로젝트, 동아리 모집 후보를 발견하고 원문에서 신청 가능 여부를 확인하는 Python 배치입니다. 수집은 GitHub Actions가 하루 한 번 실행합니다. 레이더 웹과 Windows 앱은 저장된 결과를 읽습니다.

| 구성 | 하는 일 |
| --- | --- |
| 이 저장소 | 목록 수집, 원문·신청 경로 검증, 배치 결과 전송 |
| Radar 서버와 Cloudflare D1 | 실행 잠금, 대기열, 검증 결과, 소스별 상태 저장 |
| 웹과 Windows 앱 | 소유자용 모집 목록 표시. Windows는 당일 배치 결과가 새로 있을 때 동기화 |

웹 앱·D1 배포 구성과 Windows 앱은 별도 프로젝트입니다. 이 저장소를 복제하면 수집기 테스트를 실행할 수 있습니다. 운영 워크플로는 지정된 공개 저장소와 main 브랜치에서 승인된 서버로만 실행됩니다.

## 로컬 테스트

Python 3.12에서 실행합니다.

~~~sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
~~~

CI도 같은 방식으로 테스트하며 운영 키를 받지 않습니다. 실제 배치의 Chromium 설치는 수집 워크플로가 처리합니다.

## 폴더와 주요 모듈

| 위치 | 역할 |
| --- | --- |
| `.github/workflows/collect.yml` | 일일 예약, 러너 설정, 테스트, 운영 배치 실행 |
| `.github/workflows/ci.yml` | 코드 변경 검증 |
| `app/cloud_batch.py` | 실행 잠금, 후보 등록, 대기열 처리, 결과 보고 |
| `app/sources.py` | 수집처 목록과 수집 방법 선택 |
| `app/contest_sources.py`, `app/official_programs.py`, `app/open_calls.py` | 공식 공고, 허용된 피드·API, 운영자별 모집 검증 |
| `app/collector.py`, `app/recruitment.py`, `app/verifiers.py` | 상세 페이지, 접수 일정, 신청 경로 검증 |
| `app/route_resolver.py`, `app/alternative-sources.json` | 동일 행사의 공식 대체 경로 확인 |
| `app/access_policy.py`, `app/restricted-sources.json` | 직접·간접 수집 제한 적용 |
| `tests/` | 합성 응답으로 검증 규칙, 경로 전환, 배치 처리 테스트 |

## 하루 한 번 실행

- 목표 시각은 09:17 KST입니다. GitHub 예약이 지연될 수 있어 운영 상태는 실제 시작·종료 기록으로 확인합니다.
- 운영 저장소에서 `COLLECTION_ENABLED=true`와 승인된 `RADAR_SITE_URL`을 Actions 변수에 설정합니다. `RADAR_BATCH_KEY`는 Actions Secret에 설정합니다.
- 서버의 잠금이 중복 실행을 막고, 대기열은 GitHub 러너 종료 후에도 D1에 남습니다. 수동 실행의 `force` 옵션은 당일 중복 검사만 건너뛰며, 실행 중인 잠금은 유지합니다.
- 마감 7일 이내, 신규, 오래 기다린 재검증 순으로 처리합니다. 40건씩 요청하며 검증은 최대 30분·1,000건까지 진행합니다. 미처리 항목은 다음 배치로 넘깁니다.
- 목록을 정상 확인했지만 새 후보가 없는 경우에는 0건으로 기록합니다. 접근·추출 오류나 미처리 작업이 있으면 일부 누락으로 표시합니다. 배치 전체 실패는 Actions에도 실패로 기록합니다.
- 연속 실패는 지연 재시도합니다. 차단·삭제·반복 실패 때는 같은 배치에서 확인한 공식 링크를 비교하고, 행사명·회차·일정이 일치하는 대체 원문이 없으면 점검 대기로 보냅니다. 기존 기록은 대기열에 보존됩니다.

## 수집 조건과 보안

활성 소스, 보류 사유, 이용 조건 문서는 [소스 정책](https://tech-event-radar-kr.qkdrhkgn123.chatgpt.site/source-policy)에 있습니다. HTTP 성공과 robots 허용은 콘텐츠 재사용 허가와 별도로 확인합니다. Dev-Event 목록은 자동 수집하지 않습니다. 차단된 소스에 로그인하거나 제한을 우회해 접근하지 않습니다.

이 공개 저장소에는 수집 코드와 합성 테스트를 보관합니다. 운영 데이터, 키, 브라우저 세션, DB, 개인 설정과 검토 기록은 저장소 바깥에 둡니다. 원문 HTML 보관은 기본 해제이며 개발 점검용 `RADAR_STORE_RAW=1`에서만 켤 수 있습니다. 운영 배치는 원문 HTML과 수집 결과를 Actions 아티팩트로 업로드하지 않습니다.
