# Cosmos Reason 2 · AX4LAB

Reason 2-8B를 기존 촬영 이미지와 연결하는 로컬 관측 API다. 실물/Isaac 대상을 구분하며 기존 MTC 작업 정의·경로·그리퍼 명령을 수정하지 않는다. 판단 결과는 관측 자료이고 실행 명령이 아니다. 기존 Reason1-7B는 Cosmos Transfer2.5 의존성으로 유지한다.

## 실행

```bash
ax4lab-reason2 start --backend vllm
ax4lab-reason2 status  # warming=false, loaded=true 확인

# 실행 중인 Isaac 카메라에서 현재 이미지 한 장을 복사해 분석
ax4lab-reason2 assess --target isaac --camera right_wrist --wait

# 기존 Reason 1과 비교할 때만 명시적으로 선택
ax4lab-reason2 assess --target isaac --camera right_wrist --model reason1 --wait

# 기존 실물 촬영 결과 사용: color.png + metadata.json
ax4lab-reason2 assess --target physical --camera right_wrist \
  --capture /absolute/path/inside/runtime/capture --wait

# 필요할 때만 긴 reasoning 응답 요청 (기본은 상태만 있는 JSON)
ax4lab-reason2 assess --target isaac --camera right_wrist --reasoning --wait

ax4lab-reason2 unload  # vLLM 컨테이너/모델 해제; 8791 API는 유지
ax4lab-reason2 warm    # 기본 Reason 2 미리 로드

# 명시적 비교/복구용 Transformers 실행 (자동 전환 없음)
# ax4lab-reason2 restart --backend transformers
# ax4lab-reason2 restart --backend vllm --idle-unload-s 300
ax4lab-reason2 stop    # Reason 서비스만 종료
```

실물은 기존 RGB-D 촬영 결과를 입력한다. 이 서비스가 USB 카메라를 새로 열거나 로봇을 움직이지 않는다. Isaac의 `front`, `left_wrist`, `right_wrist`는 현재 실행 중인 카메라에서 복사한다. 정지된 타임라인·오래된 라이브 프레임은 오류로 반환하고 저장 이미지로 대체하지 않는다. 저장 촬영 분석은 `recorded_capture`로 표시하며 현재 장면이라고 보고하지 않는다.

## 기존 MTC/매니퓰레이션 에이전트 API 연결

기존 `http://127.0.0.1:8787`에서 `X-AX4LAB-Target: isaac` 또는 `physical`을 명시한다. 원래 대상 라우터를 통해 8791의 공통 Reason 서비스로 연결된다. Virtual Lab에 별도 작업 편집기를 추가하지 않는다.

- `GET /api/reason/status`: 모델 다운로드·로드·활성 요청 상태
- `POST /api/reason/assess`: 비동기 관측 요청, 작업 ID 반환
- `GET /api/reason/jobs/{id}`: `RUNNING / SUCCEEDED / FAILED`, 근거·결과
- `POST /api/reason/unload`: 모델 메모리 해제
- `POST /api/reason/warm`: 비동기 사전 로드; `warming`과 `loaded`로 완료 확인

POST 인증은 기존 `/api/session`의 `X-Rebot-Token`을 사용한다. 아래 예는 카메라 관측만 수행하며 모터 명령을 만들지 않는다.

요청에 `"reasoning":true`를 넣으면 추론 모드다. 기본은 false이며 종료 토큰 없이 출력이 잘리면 FAILED로 표시한다. 결과의 `raw_response`는 외부 Cosmos 서버가 반환한 실제 응답이고, 가공한 `assessment`와 구분한다. 각 요청 폴더의 `prompt.json`에 사용 프롬프트·버전·샘플링, `raw-response.json`에 원문을 저장한다. 실패 응답도 원문이 있으면 보존한다.

요청에 `"model":"reason1"` 또는 `"model":"reason2"`를 넣어 선택할 수 있다. 생략하면 Reason 2이며, 다운로드 미완료 시 Reason 1로 자동 대체하지 않는다. 모델은 동시에 한 개만 GPU에 올리고 선택을 바꾸면 이전 모델을 해제한다. 응답의 모델 ID와 리비전은 실제 사용 모델이다. 상태의 `models`는 각각의 다운로드 상태, `loaded_model`은 현재 로드된 모델이다.

```python
import json, time, urllib.request
base = 'http://127.0.0.1:8787'
with urllib.request.urlopen(base + '/api/session') as f:
    token = json.load(f)['token']
headers = {'Content-Type': 'application/json',
           'X-Rebot-Token': token, 'X-AX4LAB-Target': 'isaac'}
def call(path, payload=None):
    req = urllib.request.Request(base + path, headers=headers,
        data=None if payload is None else json.dumps(payload).encode())
    with urllib.request.urlopen(req, timeout=15) as f:
        return json.load(f)
job = call('/api/reason/assess', {
    'source': {'kind': 'isaac_camera', 'camera': 'right_wrist'},
    'context': {'task_id': 'example', 'stage_id': 'grasp_observation'}
})
while job['status'] == 'RUNNING':
    time.sleep(1)
    job = call('/api/reason/jobs/' + job['id'])
print(json.dumps(job, ensure_ascii=False, indent=2))
```

저장 실물 촬영 요청은 `source`를 다음으로 바꾼다:

```json
{"kind":"capture","camera":"right_wrist","directory":"/absolute/runtime/capture"}
```

허용 디렉터리는 실제 작업공간 `.runtime` 또는 `work/rs-observer` 하위다. `color.png`와 `metadata.json`, 또는 Isaac의 `right_wrist.png`와 `right_wrist.json` 형식을 읽는다. 시뮬레이션 여부와 카메라 방향을 메타데이터로 확인한다. 원본 촬영 시간, 판단 완료 시간, 이미지 SHA-256, 원본 프레임/TF/관절 메타데이터, 모델 리비전을 결과에 보존한다. `context`는 호출자가 전달한 연결 정보이며 작업 실행 증명이 아니다.

기본 응답의 `result.assessment`는 `{"state":"held"}`, `{"state":"empty"}`, `{"state":"uncertain"}` 중 하나다. 기본 모드에서는 설명·근거 배열을 생성하지 않는다. `reasoning:true`를 명시한 상세 모드에서만 `evidence`와 `limitations`를 반환한다. 응답의 `response_mode`로 `state`/`detailed`를 구분한다. 모델이 유효한 최종 JSON을 반환하지 못하면 요청은 실패한다. 파지력·미끄러짐·정확한 좌표나 실행 가능 여부는 정지 RGB 이미지로 확정하지 않는다. 현재 자동 MTC 분기나 자동 재집기는 연결하지 않는다.

## 설치 재현

Python 3.12, NVIDIA GB10/aarch64, CUDA 13.0 PyTorch 경로다. Isaac/LeRobot/Cosmos Transfer 환경과 별도로 설치한다.

```bash
cd /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit
uv venv --python 3.12 ~/.local/share/ax4lab/cosmos-reason2
uv pip install --python ~/.local/share/ax4lab/cosmos-reason2/bin/python \
  torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cu130
uv pip install --python ~/.local/share/ax4lab/cosmos-reason2/bin/python \
  -r integrations/cosmos_reason2/requirements.txt
chmod +x integrations/cosmos_reason2/control.py
ln -s "$PWD/integrations/cosmos_reason2/control.py" ~/.local/bin/ax4lab-reason2
ax4lab-reason2 download
# ARM64/CUDA13 공식 이미지. 아래 digest의 실제 버전은 vLLM 0.20.0이다.
docker pull vllm/vllm-openai@sha256:04563c302537a91aa49ebdfbceda96111c5712275999b7e8804fa598f0b5641d
ax4lab-reason2 start --backend vllm
```

모델: `nvidia/Cosmos-Reason2-8B`, 고정 리비전 `a9fae2cf89dc64db96b12860417f0eb403013bb9`. Hugging Face에서 해당 계정의 접근 승인이 필요하다. 실행 중 모델을 자동 다운로드하지 않는다. 기본 vLLM 백엔드는 서비스 시작 시 비동기로 가중치를 미리 올린다. `warming=false`와 `loaded=true`가 준비 완료다. 기본 `idle_unload_s=0`은 로드한 모델을 유지하며, `unload`나 `stop`으로 해제한다. 값은 `.runtime/cosmos-reason2/settings.json`에 저장하며 `restart --idle-unload-s 300`처럼 바꿀 수 있다. 부팅 자동 시작은 없다. 최초 컨테이너 시작에는 모델 로딩·커널 준비가 필요하며, 최초 이미지 요청에도 추가 초기화가 있을 수 있다.

동시 요청은 한 개이고 공개 관측 API는 대기열에 누적하지 않는다. vLLM은 BF16, 컨텍스트 4096, KV 캐시 2 GiB, 이미지 1장/최대 768 이미지 토큰, 영상 입력 0, 프로세서 캐시 0.25 GiB, CPU 8개 한도다. 호스트 메모리 cgroup 한도 40 GiB·추가 swap 없음이며 이는 GB10 GPU 통합 메모리 전체의 하드 상한을 의미하지 않는다. 모델 가중치 자체는 약 16.62 GiB, 초기 측정의 전체 호스트 사용량 증가는 약 21~24 GiB였다. 실제로는 Isaac 등과 메모리를 공유하므로 시작 전 가용 메모리 32 GiB를 확인한다.

기본 상태 출력 상한 32토큰, reasoning 1024토큰이다. 기본 프롬프트는 `ax4lab-grasp-2026-12-04-state-v1`이며 판정 기준과 입력 사진은 유지하고 출력만 상태로 줄였다. reasoning은 더 오래 걸리며 한도 안에 최종 답을 못 낼 수 있다. 이 경우 성공 판정을 만들지 않고 원문을 남긴다. vLLM 기본 모드는 JSON schema로 출력 형식을 제한하지만 판정의 정확성을 보장하지 않는다. 샘플링은 공식 가이드의 direct 0.7/0.8/top-k20/presence1.5, reasoning 0.6/0.95/top-k20/presence0, seed42를 쓴다. Transformers 복구 백엔드는 네이티브 presence penalty·JSON grammar를 사용하지 않으며 실제 차이를 `prompt.json`에 기록한다. API 요청은 로컬 주소로만 받는다. 부팅 자동 시작은 등록하지 않는다.

비교용 Reason 1은 기존 캐시의 `nvidia/Cosmos-Reason1-7B@3210bec0495fdc7a8d3dbb8d58da5711eab4b423`를 사용한다. Transfer 환경은 수정하지 않는다. 최초 로딩 시간은 답변 생성 시간과 별개이며 `elapsed_s`에 로딩을 포함한 전체 시간, `generation_s`에 답변 생성 시간을 기록한다.

vLLM 내부 포트는 `127.0.0.1:8792`이며 로컬 전용 인증 키를 사용한다. 공개 경로는 기존 `8787 → 8790 → 8791`을 유지한다. 컨테이너 `ax4lab-cosmos-vllm`만 소유 라벨을 확인해 종료하며, API 프로세스가 비정상 종료됐어도 `stop`으로 잔여 컨테이너를 정리한다.

런타임: `.runtime/cosmos-reason2/service.log`, 각 `{job_id}/input.png`, `observation.json`, `job.json`. 모델 가중치·촬영 파일·계정 토큰은 배포 코드에 포함하지 않는다.

## 출처

- [NVIDIA Cosmos Reason 2 공식 저장소](https://github.com/nvidia-cosmos/cosmos-reason2)
- [공식 Transformers 추론 예제](https://github.com/nvidia-cosmos/cosmos-reason2/blob/main/scripts/inference_sample.py): Qwen3VL 모델·프로세서, 미디어→텍스트 순서, SDPA 기반 추론을 따른다.
- [Cosmos-Reason2-8B 모델 카드](https://huggingface.co/nvidia/Cosmos-Reason2-8B): 모델 용도·배포 조건·한계.

- [NVIDIA DGX Spark vLLM playbook](https://github.com/NVIDIA/dgx-spark-playbooks/blob/main/nvidia/vllm/README.md)
- [Cosmos Reason 2 deployment reference](https://docs.nvidia.com/cosmos/2.2.0/reason2/reference.html)
- [공식 Reason 2 프롬프트 가이드](https://nvidia-cosmos.github.io/cosmos-cookbook/core_concepts/prompt_guide/reason_guide.html)
