# 테이블 기준 좌표와 실측점 점검

`rebot-planning check-frames`는 현재 작업공간에서 MoveIt과 같은 URDF를 조립해 양팔 베이스와 기본 간격에서의 압축면 중심 좌표를 출력한다. ROS와 장비 연결 없이 실행된다. 기준은 테이블 상면 중앙의 UTM 쪽 끝이며 +X는 테이블 안쪽, +Y는 왼팔 쪽, +Z는 위쪽이다.

**저장 캡처 대조** — `rebot-planning check-frames --capture /path/to/metadata.json`을 실행한다. 여러 캡처는 `--capture`를 반복한다. 손목 D405의 시리얼·팔·광학 프레임을 확인하고, 저장된 여섯 관절각으로 복원한 현재 카메라 자세와 캡처 당시 자세의 차이를 mm·도로 출력한다. 상판 정합을 적용한 기록은 원본 `nominal_world_camera`와 비교한다. 받침대 설치가 달랐던 캡처는 모델이 일치하지 않는 것으로 보고한다.

**실측 검증** — 테이블 기준으로 별도 측정한 기준점과 같은 시점의 카메라 관측점 또는 집게 접촉점을 짝짓는다. 다음은 형식을 보여 주기 위한 가상 수치이며, 파일은 현장에서 잰 값으로 작성한다.

```json
{
  "schema": "rebot.frame-survey.v1",
  "samples": [
    {"frame":"right_tcp","capture":"right-touch/metadata.json","gripper":"soft","survey_world_mm":[200,12,120]},
    {"frame":"left_camera_color_optical_frame","capture":"left-observe/metadata.json","optical_point_m":[0.01,0.02,0.22],"survey_world_mm":[320,18,15]}
  ]
}
```

- `capture`는 조사 파일 기준 상대 경로 또는 절대 경로다. 손목 메타데이터는 기존 `tools/grasp_capture.py` 형식을 사용한다. 각각의 실제 접촉/촬영 자세에서 얻은 기록을 넣는다.
- TCP는 장착한 집게 종류(`hard` 또는 `soft`)와 실제 작업점의 접촉 위치를 기록한다. 두 종류 모두 현재 URDF에서 같은 명목 TCP를 사용하므로 집게를 바꾼 뒤에는 새로 측정한다.
- 카메라는 컬러 광학 좌표(X 오른쪽, Y 아래쪽, Z 앞쪽)의 3D점을 m로 입력한다. 픽셀이나 보정 전 깊이 영상 좌표를 그대로 넣지 않는다.
- 고정 D555는 `frame`을 `front_camera_color_optical_frame`으로 지정하고, 조사 파일 최상위 `front`에 `serial`과 `world_from_color_optical`을 넣는다. 후자는 외부 보정에서 구한 광학 좌표 → 테이블 world의 4×4 행렬(행 단위 배열, 이동 m)이다. D555는 손목 `capture`가 필요 없다. 맞춤에 사용하지 않은 별도 기준점으로 검사한다.

`rebot-planning check-frames --survey survey.json --max-error-mm 3`은 예시 허용치 3mm로 각 점의 XYZ 오차와 공간 거리를 검사한다. 실제 허용치는 작업자가 정한다. 종료 코드 0은 요청한 비교 통과, 1은 캡처 불일치 또는 실측점 허용치 초과, 2는 입력 오류다. 한 자세나 한 점의 결과만으로 자세 전체의 보정 정확도를 판정할 수 없다. TCP는 서로 다른 손목 방향에서, 카메라는 작업영역에 분산된 기준점과 여러 깊이에서 확인한다. 이 명령은 장비 설정을 저장하지 않는다.

현재 남은 실측은 테이블과 UTM 사이의 X 간격(모델 가정 10mm), 공통 상면·바닥 높이(사진 판독 약 565mm), 좌우 hard/soft 집게 각각의 실제 작업점, 손목 D405 두 대의 외부 보정 및 D555의 고정 설치 자세다. UTM의 평면상 정렬 방향과 받침대 바닥 여유는 사용자 측정값이며, 조립·설치 오차까지 잰 값은 아니다.
