# Cosmos Reason 연결 검증 · 2026-12-04

실제 실행 작업공간과 배포 저장소에 관측 API를 추가했다. 모델 가중치와 계정 정보는 코드에 포함하지 않는다.

## 설치와 API

- 별도 Python 3.12 환경, PyTorch 2.9.1+cu130, Transformers 4.57.3, GB10에서 실제 CUDA 추론.
- Reason 2-8B 고정 리비전 `a9fae2cf89dc64db96b12860417f0eb403013bb9`. 17.53GB 가중치 4개를 다운로드하고 Hugging Face 공식 LFS SHA-256과 전부 대조했다.
- 기존 Reason 1-7B 리비전 `3210bec0495fdc7a8d3dbb8d58da5711eab4b423`도 같은 API에서 명시적으로 선택 가능하다. Transfer 설치는 유지했다.
- 기존 8787 API → 8790 대상 라우터 → 8791 Reason 서비스 연결을 실물/Isaac 각각 확인했다. GUI 편집이나 작업 동작 변경은 없다.
- API·대상 구분·원본 관측 정보·모델 선택·응답 정규화 관련 **26개 테스트 통과**. 저장 작업 7개 전체 파일 해시가 변경 전과 같다.
- Isaac 카메라는 현재 프레임을 복사했다. 실물은 기존 촬영 파일을 사용했다. 이번 확인에서 실물 로봇을 움직이거나 실물 카메라를 새로 점유하지 않았다.

## Reason 2 실제 응답

| 입력 | 판정 | 생성 시간 | 요청 ID |
| --- | --- | --- | --- |
| Isaac 오른손목 현재 프레임: 빈 집게 | `empty` | 8.73초 | `0f2209115bdb44ccbbf489e9eb8da4bb` |
| 실물 저장 프레임: 프린터 앞 빈 집게 | `empty` | 9.18초 | `bb299497af0f4756b67be0ffe9703892` |
| 실물 저장 프레임: 집게 사이 빨간 시편 | `held` | 12.43초 | `08bff95019de4ed295685ff3e8b57d68` |

첫 요청의 전체 시간은 106.77초로, 약 98초의 최초 모델 로딩/전처리를 포함한다. 모델이 이미 로드된 다음 두 요청의 전체 시간은 각각 9.27초, 12.54초였다. `generation_s`는 전체 소요 시간과 구분한다.

이는 세 장의 입력에 대한 동작 점검이며 파지 성공률 벤치마크가 아니다. 마지막 이미지에서 시편이 손가락 사이에 있는 것은 보이지만, 파지력이나 미끄러짐 저항을 정지 RGB 영상으로 검증한 것은 아니다.

## Reason 1 비교 결과와 수정

Reason 1도 실제 추론 응답을 받았다. 최초 응답은 근거를 JSON 배열 대신 문자열로 주고 `limitations`를 생략했다. 연결 코드는 그 표현 차이를 정규화하도록 수정했다. 잘못된 상태 문자열이나 근거가 없는 비정상 응답을 임의로 성공 판정으로 만들지는 않는다.

- Isaac 빈 집게: `empty`, 생성 13.22초, 요청 `8624d5238699420e9145785e30f544ad`.
- 실물 프린터 빈 집게: `empty`, 생성 17.38초, 요청 `8345b4c31a5c4e10b39163aae6f8a435`. 다만 프린터 내부를 차량 적재함으로 설명하는 오류가 있었다.
- 프린터·카메라 위치 설명을 넣은 추가 요청에서는 프린터로 설명하고 `empty`를 반환했다. 요청 `7658c0ac98d944b79b6ea1202579470e`.
- 빨간 시편이 집게 사이에 보이는 이미지: **잘못된 `empty`**, 생성 9.54초, 요청 `c53fc6af6bb842bbba27e83311fdd730`. Reason 2에는 같은 파일과 기본 질문으로 입력해 `held` 응답을 받았다.

Reason 1의 API 연결 성공과 시각 판정 정확도는 구분한다. 모델 응답을 자동 로봇 실행 권한이나 MTC 성공 신호로 연결하지 않았다.

## 메모리와 최종 상태

모델은 동시에 하나만 로드한다. Reason 1에서 300초 유휴 후 자동 해제를 확인했고, Reason 2 검증 후 명시적 unload도 확인했다. API는 실행 중이며 기본 모델은 Reason 2, 현재 모델 가중치는 GPU에서 해제돼 있다. 다음 요청에서 다시 로드한다. 부팅 자동 시작은 등록하지 않았다.

현재 Isaac 피드백도 정상이며 오류가 없다. 판단 요청이나 API 조회는 모터·토크·기존 작업을 시작하지 않는다.

원본 증거는 `.runtime/cosmos-reason2/verification.json`, `reason1-verification.json`, 각 요청 폴더의 `job.json`, `input.png`, `observation.json`, `model-response.json`에 보관한다. 실행 명령과 HTTP 예제는 [사용법](../integrations/cosmos_reason2/README.md)에 있다.

## 후속: DGX Spark vLLM 전환과 공식 구조화 프롬프트

같은 Reason2-8B 가중치 리비전을 유지하고, 공식 vLLM ARM64 이미지 `sha256:04563c302537a91aa49ebdfbceda96111c5712275999b7e8804fa598f0b5641d`로 추론 서버를 분리했다. 실제 이미지 내부는 vLLM 0.20.0, PyTorch 2.11.0+cu130, Transformers 5.6.2였다. NIM이나 전체 VSS를 설치한 것으로 표시하지 않는다. API는 기존 8787→8790→8791을 유지하고, 8791이 인증된 loopback 8792 vLLM에 관측을 보낸다.

초기 컨테이너 준비는 123.43초(가중치 적재 18.52초 포함), 최초 이미지 요청은 추가 초기화로 24.61초였다. 같은 기존 프롬프트·동일 이미지·이미지 SHA-256 대조로 반복 측정한 생성 시간은 2.96~3.05초였다. 기존 Transformers의 8.73~12.43초보다 짧았지만, 빨간 시편 사진의 답이 held→empty로 바뀌었다. 모델 교체가 아니라 런타임 교체였으며, 이 단계의 속도만으로 성공을 선언하지 않았다.

해당 이미지의 HF 4.57.3/5.6.2 전처리 픽셀·image_grid는 정확히 같았고, 최종 입력 토큰 459개도 전부 같았다. prefix cache salt를 바꿔도 empty가 유지됐다. 따라서 이 비교에서 입력 텍스트나 기본 픽셀 전처리 차이는 배제했으나, 엔진 내부 수치 연산 중 어느 부분이 답을 바꿨는지까지 규명한 것은 아니다. 증거: `.runtime/cosmos-reason2/input-equivalence.json`.

사용자 요청에 따라 공식 Reason 2 프롬프트 가이드를 읽고 다음 구조를 적용했다:

- 가벼운 시스템 문장, 이미지→사용자 지시 순서.
- 카메라가 달린 자기 집게와 다른 팔의 집게 구분.
- 관찰 대상, held/empty/uncertain 의미, 정지 영상의 한계, 출력 형식 분리.
- 실제 관찰 근거를 필수로 하는 JSON schema. 형식 제약은 시각적 정확성을 보장하지 않는다.
- direct: temperature0.7/top-p0.8/top-k20/presence1.5; reasoning: 0.6/0.95/20/0.0. 비교 seed42.
- 기본은 짧은 JSON, `--reasoning`/`reasoning:true`는 명시적 옵션. 긴 추론 실험에서는 768토큰·약 93초를 소진하고 최종 답이 없던 사례가 있어, 잘린 답을 성공으로 간주하지 않는다.
- 원본 외부 모델 응답과 실제 프롬프트/샘플링을 저장하고 API에 반환한다. 모델 원문과 정규화 assessment를 구분한다.

실물 저장 사진 12장을 사용해 기존 프롬프트·구조화 후보들을 비교했다. 더 길어진 제약이나 더 짧은 프롬프트가 오히려 오판을 늘리는 사례가 있어, 비교상 가장 나았던 `ax4lab-grasp-2026-12-04-v4`를 선택했다. 최종 구조화 응답 12/12가 형식 검증을 통과했으며, 생성 시간 중앙값은 **6.174초**, 범위 **5.637~7.982초**였다. 이전 3초 비교와는 프롬프트·출력 길이가 다르다.

**정확성 한계:** 3번 사진은 접촉 영역이 가려져 있는데 empty/open이라고 단정했고, 4번은 테이블 위 시편과 열린 집게를 held라고 판단했다. 일부 근거 문장에도 과장이나 다른 팔과의 혼동이 남는다. 따라서 이 결과를 파지력 측정이나 실제 작업 성공률로 보고하지 않으며, 자동 모터 명령·MTC 성공/재시도 분기에 연결하지 않는다. 12장의 동작 점검을 정확도 벤치마크로 부르지 않는다.

사진·이전/이후 raw 응답·보낸 프롬프트를 같이 보는 로컬 보고서: `.runtime/cosmos-reason2/review/index.html` (약 94KB HTML, 이미지 지연 로딩, 자동 갱신/3D 렌더링 없음). 원본 비교 데이터는 `expanded-verification.json`, `v4-verification.json`, `probe-cookbook.json`에 있다. 실패한 후보 데이터도 보존했다.

서비스는 시작 시 비동기 preload, 기본 idle_unload_s=0으로 모델 유지, explicit unload/stop과 선택적 idle timeout을 지원한다. KV2GiB/컨텍스트4096/1요청/이미지 캐시0.25GiB/호스트 cgroup40GiB(추가 swap 없음)로 제한한다. GB10 통합 GPU 할당 전체를 cgroup만으로 보장한다고 주장하지 않는다. API 비정상 종료 후 남은 소유 컨테이너 정리, 중복 시작 잠금, 저장 실패 때 요청 잠금 해제, 출력 잘림·모델 불일치·엄격한 최종 JSON 검증을 추가했다. 관련 테스트 **42개 통과**; 저장 작업 7개 SHA-256은 그대로다.

참고 자료:
- [NVIDIA DGX Spark vLLM playbook](https://github.com/NVIDIA/dgx-spark-playbooks/blob/main/nvidia/vllm/README.md)
- [Cosmos Reason2 deployment reference](https://docs.nvidia.com/cosmos/2.2.0/reason2/reference.html)
- [공식 Cosmos Reason2 Prompt Guide](https://nvidia-cosmos.github.io/cosmos-cookbook/core_concepts/prompt_guide/reason_guide.html)
- [NVIDIA NIM Cosmos Reason2 API 예제](https://docs.nvidia.com/nim/vision-language-models/1.7.0/examples/cosmos-reason2/api.html)

### 최종 API 재확인

최종 재시작 후 8787 API를 통해 실물 저장 영상 2장과 Isaac 현재 프레임 1장을 다시 확인했다. 모두 vLLM·선택 프롬프트 v4·완료된 raw 응답으로 반환됐다. 첫 이미지에는 추가 초기화가 포함됐다.

| 입력 | 판정 | 생성 시간 | 요청 ID |
| --- | --- | --- | --- |
| 저장 영상: 빨간 시편과 집게 | held | 28.907초 (재시작 후 첫 이미지) | f4c90f3bb4fc4590bdcc947cd264cf75 |
| 저장 영상: 프린터 앞 빈 집게 | empty | 5.569초 | 074182b80443419d8a061948ca0edadf |
| Isaac 오른손목 현재 프레임 | empty | 6.998초 | 230db071ea5b404485be947103736bb6 |

최종 상태는 Reason2 로드 완료, warming=false, active_job=null, last_error=null, idle_unload_s=0이다. 앞선 Transformers 점검 때의 unload 상태와 구분한다. Reason1도 vLLM에서 실제 응답 호환성을 확인한 뒤 Reason2로 복귀했다. 저장 작업 7개는 변경되지 않았다. 증거: `.runtime/cosmos-reason2/final-vllm-verification.json`.

비교표 상단에 기존/변경 System·User 전문과 샘플링을 나란히 표시하고 사진별 원문 옆에도 실제 프롬프트를 표시했다. 프롬프트뿐 아니라 샘플링·JSON 출력 제약도 달라진 비교임을 명시했다.


## 후속: 상태만 출력 및 오른팔 전체 MTC 실행

사용자 지시에 따라 기본 응답을 `{"state":"held|empty|uncertain"}` 한 필드로 줄였다. 버전은 `ax4lab-grasp-2026-12-04-state-v1`이며 직접 응답의 출력 예산은 32토큰이다. `reasoning:true`를 명시하면 기존 상세 근거/한계와 추론 형식을 사용한다. 원본 응답·실제 전송 프롬프트·카메라·작업 실행 ID는 계속 저장한다. 모델 가중치, 샘플링, 로봇의 제어/파지/홈 동작은 변경하지 않았다.

동일한 12장 RGB 입력을 비교했다. PNG 인코딩이 다른 7장도 디코딩한 RGB 픽셀은 모두 일치한다. 모델 적재 후 생성 시간 중앙값 **1.358초**, 범위 **0.884–1.406초**, 출력 **7–10토큰**이었다. 이전 상세 응답의 중앙값은 6.174초다. 재시작 후 첫 이미지 요청 20.736초는 초기화가 포함되어 반복 통계에서 제외했다. 이는 생성 시간이며 촬영/대기/경로 계획 전체 시간과 다르다.

형식 검사 12/12 통과를 시각 판정 정확도로 해석하지 않는다. 2번 사진은 다른 팔의 파지를 자기 집게의 파지로 혼동해 이전 empty에서 held로 바뀌었다. 3번 가림/잘림과 4번 테이블 위 시편의 오판도 남았다. Cosmos 출력은 관찰 기록이며 MTC 분기·재시도·실물 모터 명령을 유발하지 않는다. 비교표와 각 사진에 실제 프롬프트/샘플링/raw 응답을 추가했다: `.runtime/cosmos-reason2/review/state-only.html`. 예전 index는 상세 실험의 과거 기록임을 표시하고 새 비교표로 연결한다.

### 실행 중 확인된 Isaac 장면 차이

첫 Isaac 실행 `0b4d8cc3a22e4973abb84eb81e119e72`는 집기 이전 연결 경로 계산 중 `cas_scale_robot_clearance`와 `grasp_search_specimen` 충돌로 후보를 반복 탈락시켰다. 실물 ROS73과 Isaac ROS75의 실제 ACM을 조회해, 실물에는 이 쌍의 허용값이 있고 Isaac에서는 시편 행이 없는 것을 확인했다. 이전 시편 제거 때 사라진 행을 실물 ScaleScene은 주기적으로 복원하지만 Isaac은 장면 최초 로드에만 설정하고 있었다.

계산을 취소하고 기존 home_right 서비스로 시뮬레이션을 홈복귀했다(최대 관절 오차 약 0.026°). Isaac의 기존 장면 확인 타이머에서 idle일 때 실물과 같은 `allow_table_support` 계약을 복원하도록 수정했다. 형상/위치/실제 짐판/로봇 충돌 조건은 유지하며, 추가 대형 메시 갱신이나 렌더링을 하지 않는다. 회귀 검사는 시편–여유박스 쌍만 복원되고 실제 짐판·로봇 접촉은 허용하지 않으며 무관한 ACM 값도 보존함을 확인한다. 물리 제어기는 그대로 두고 Isaac Search 어댑터만 재시작했다.

Cosmos/API 관련 44개와 Isaac 장면·그리퍼 관련 4개 검사가 통과했다. 기존 저장 작업 7개의 파일 해시/리비전은 모두 그대로다. 실제 실행 소스와 배포 저장소 `vr-moveit/`에 동일 변경을 반영했다.


### 전체 사이클 결과

같은 저장 작업 `printer-scale-utm-right` **r9**를 기존 `/api/runs`로 실행했다. 프린터 관측 → 집기 → 프린터 밖 이동 → 저울 안착/열기 → 재파지 → UTM 안착/열기 → 후퇴 → 홈의 전체 동작을 실행했다.

| 대상 | 실행 ID | 결과 | 전체 경과 시간 |
| --- | --- | --- | --- |
| 실물 | `827caf93610349d7ace4bccea6271f44` | SUCCEEDED / home_reached=true / held=false | 161.9초 |
| Isaac PhysX | `2dbec0bd5b214b81b9cc44db917def17` | SUCCEEDED / home_reached=true / held=false | 351.8초 |

실물은 기존 제어기/모터 프로세스를 재시작하거나 토크 OFF하지 않았다. 종료 후 오른팔 실측 홈 오차 최대 약 0.30°, fault 없음, tracking 없음, 토크 ON이다. 실물 집기/놓기 성공은 기존 접촉 추정·MTC 실행 완료 기록에 따른 것이며, 별도 사후 카메라 검증으로 바꿔 부르지 않는다.

Isaac은 실제 PhysX 시편 위치를 읽어 `[-0.2837032, 0.0004886, 0.1100002] m`임을 확인했다. UTM 짐판 중심 `[-0.285, 0, 0.085] m`, 50mm 시편을 기준으로 XY 중심 오차는 약 1.386mm이고 시편 바닥은 짐판 위에 있다. 오른팔 홈 오차 최대 약 0.024°, fault 없음이다. 시편 위치를 강제로 옮기거나 USD에 로봇 장착을 만들어 성공 처리하지 않았다. 완료 후 MoveIt에서 시편이 제거된 뒤에도 저울 여유박스 접촉 허용값이 자동으로 복원된 것을 조회했다.

**계량은 미완료:** 실물은 AX4LAB의 CAS MWII Plus 연결이 없어 값을 받지 못했다. Isaac은 보정된 저울 힘 센서를 구현하지 않아 실물 CAS에 접근하거나 가짜 값을 반환하지 않는다. 둘 다 기존 작업에 저장된 `weight unavailable` 시 UTM으로 계속하는 정책으로 완료했다. 위 SUCCESS는 계량값 확보 성공을 뜻하지 않는다.

Cosmos 관측은 작업을 막지 않는 별도 요청으로 실행했다. 실물은 기존 MTC가 촬영한 새 D405 파일 4장을 이용했으며 1.366–1.454초였다. 실물에 추가 촬영을 끼워 넣거나 연속 카메라 소유권을 새로 잡지 않았으므로 파지 후 연속 상태 검증으로 주장하지 않는다. Isaac은 실행 중 현재 손목 프레임을 약 15초 간격으로 읽었고 held/empty 변화가 기록됐다. 이동 중이나 가려진 장면의 오판도 있어 제어 신호로 사용하지 않는다.

최종 요약/관측/단계 기록: `.runtime/cosmos-reason2/mtc-state-final.json` 및 `mtc-state-{target}-{run_id}.json`. 최초 취소된 Isaac 기록도 삭제하지 않았다. 기존 작업 7개 해시는 그대로이며 이번 요청에서 커밋/푸시는 하지 않았다.
