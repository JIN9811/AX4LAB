# RViz 화면 갱신 지연 — 2026-10-11

사용자가 RViz 반응이 느리다고 보고해 화면 렌더링과 ROS 자세 전달을 따로 확인했다. 이번 수정은 시각화 설정만 바꾸며 IK, 상대 pose 배율, 관절 속도 제한, JTC 보간 시간은 바꾸지 않는다.

## 원인과 변경 경로

| 경로 | 변경 전 | 변경 후 | 이유 |
|---|---|---|---|
| `tools/mock.py` | RViz 실행 시 `LIBGL_ALWAYS_SOFTWARE=1` 강제 | 기본 `--gpus all`, `NVIDIA_DRIVER_CAPABILITIES=graphics,display,utility`; CPU 방식은 `--software-rendering`으로 명시 | Spark의 GB10을 쓰지 않고 CPU로 모델을 그리고 있었다. 기존 RViz 프로세스 누적 CPU 지표는 약313%(코어 약3개)였다. |
| `src/rebot_vr_mock/launch/mock.launch.py` | robot_state_publisher 기본 `publish_frequency=20.0` | `100.0` 명시 | 관절 상태는100Hz여도 TF가 약18Hz로 제한돼 화면이 모든 자세를 전달받지 못했다. |
| `src/rebot_vr_mock/config/mock.rviz` | Frame Rate 미지정, 실제 화면 표시 약31fps | `Frame Rate: 60` | GPU 렌더링 후 화면 갱신 목표도60fps로 맞춘다. |

TF 설정은 발행 **상한**이다. 100Hz 입력과100Hz 상한이 같으면 타이밍 경계 때문에 일부 샘플을 건너뛰므로 실제 TF가 정확히100Hz라고 주장하지 않는다. 변경 직후 별도 화면 프로세스 상태에서 측정한 TF는 약63.7Hz, joint_states는100.0Hz였다.

## 검증과 범위

GPU RViz에 두 팔과 테이블이 표시되고 `Global Status: Ok`인 것을 화면으로 확인했다. `nvidia-smi`에서도 RViz가 NVIDIA 그래픽 프로세스로 나타났다. 임시로 분리했던 RViz 컨테이너는 삭제하고, 사용자 요청에 따라 주 mock 컨테이너를 GPU 설정으로 재생성했다. 시작 자세는 공식home0, 모드는HOLD로 유지한다. 실제 로봇 장치는 매핑하지 않는다.

기존 CPU 렌더링 상태의12초 수동 구독 측정에서 joint_states는98.1Hz, TF는17.9Hz였다. 그 구간에는 최대 약290ms의 수신 간격도 있었지만 그것이 전부 렌더링 때문이라고 단정하지 않는다. GPU 적용 후 측정은 `evidence/rviz-latency.json`에 저장한다. 입력이 없는 HOLD에서의 측정은 Quest 손동작부터 화면까지의 전체 지연을 증명하지 않는다.

실제 움직임이 여전히 늦게 따라온다면 화면 FPS와 별개로 입력 timestamp, IK 목표, 실제 관절 추종을 함께 측정해야 한다. 그 확인 없이 속도 제한이나 제어 필터를 바꾸지 않는다.

## 재실행

```bash
python3 tools/mock.py stop
python3 tools/mock.py start --rviz
```

GPU가 없는 환경에서는 마지막 명령에 `--software-rendering`을 붙인다. 이 옵션은 명시적 대체 경로이며 NVIDIA 오류를 조용히 CPU 렌더링으로 숨기지 않는다. 화면 해상도는 변경하지 않았다. Quest SDK/인증 브리지는 기존 XRoboToolkit 실행 절차를 따른다.

참고: [NVIDIA 공식 GPU·graphics/display 설정](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/docker-specialized.html), [ROS robot_state_publisher 파라미터](https://github.com/ros/robot_state_publisher/tree/jazzy).
