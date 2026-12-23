# 현재 장비 환경과 VR 텔레옵 — 2026-11-17

VR 실행은 현재 공용 모델과 설정을 그대로 읽는다. 45° 받침대, 테이블, QM100T UTM, 양팔 집게는 별도의 VR 복제 모델을 만들지 않는다. 집게 종류는 `config/gripper-assets.json`을 따른다. 현재 선택은 양쪽 모두 `soft`다.

실측 표시를 사용하는 VR 그래프에도 기존 `tools/scale_scene.py`를 연결했다. 저울의 외형과 충돌체는 planning과 같은 에셋·`config/scale-scene.json`을 사용하고 RViz의 `CAS scale` 항목으로 표시한다. 현재 저울 위치 설정은 `measured: false`인 임시 배치이며, 이번 변경에서 새로 실측하거나 보정하지 않았다.

## 집게 좌표 일치

실측 표시, 가상 시작 자세, VR 트리거 목표, 모터 출력에 같은 모델 좌표 비율을 적용한다.

```text
모델 관절 좌표(m) = 모터 상대각(rad) / 5.0 × 0.05
모터 목표(rad) = min(270°, 모델 관절 좌표(m) / 0.05 × 5.0)
```

모델 관절 좌표는 실제 두 턱 사이 간격을 뜻하지 않는다. 트리거의 최대 개방 목표는 기존 270°에 해당하는 약 47.1239 mm다. 모델의 50 mm 범위와 실측 피드백 표현은 유지한다. 종전 VR 출력은 실측 270°를 약 254.5°로 바꾸는 비율 불일치가 있었다.

## 실행 경로

기존 Quest → 상대 pose → Placo IK → 가상 JTC → LeRobot → 단일 CAN owner 경로를 유지한다. VR owner에서도 기존 `--isolated-telemetry` 옵션을 사용해 ROS 상태 발행을 별도 프로세스로 옮겼다. child는 CAN을 열지 않는다. 모터 이득, 영점, 팔 관절 범위, 버튼 매핑, 자동 토크 동작은 바꾸지 않았다.

시작 명령과 연결 절차는 [LeRobot VR 통합 문서](lerobot-vr-integration.md)를 따른다. 실행 파일 수정은 다음 새 VR 프로세스부터 적용된다. 기존 그래프를 재사용 중이라면 이미 실행 중인 Python 노드에는 소스 수정이 즉시 반영되지 않는다.

실제 실행 작업공간은 `outputs/rebot-vr-moveit`, 배포 저장소의 대응 경로는 `outputs/rebot-b601-rs-setup/vr-moveit`다. 배포 저장소만 수정해도 실행 코드가 자동으로 갱신되지는 않는다.

## 검증 범위

- 집게 변환, 초기화, pose sync, broker, telemetry 프로세스, motor lifecycle 회귀 검증.
- 현재 45° 설치 모델의 Placo IK 검증: 위치·회전 추종, 속도 제한, 잘못된 입력 처리.
- ROS 2 Jazzy의 격리된 가상 그래프에서 UTM 충돌체 6개, 저울 충돌체 2개, 집게 부착물 4개와 양팔 45° mount를 확인했다. 초기화 후 HOLD와 실측 seed 1 rad → 10 mm를 확인했다.
- 가상 검증 컨테이너는 네트워크와 하드웨어 장치 없이 실행했고 `/lerobot/targets` publisher는 0개였다. 실제 모터나 Quest 세션은 시작·재시작하지 않았으므로 실기 추종 성능과 지연은 이번 검증에 포함하지 않는다.
