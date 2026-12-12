# 카메라에 보이는 X2D 내부

2026-11-28. 내부도 인식·학습 영상의 배경이므로 외함 외관과 같은 검토 대상으로 취급한다. 보이는 형상, 가림, 표면 색·반사와 조명이 모두 필요하다. 이번 결과는 **사진을 근거로 보완한 가상 모델**이며, 실제 카메라와 영상 정합을 끝낸 모델이 아니다.

## 이번 수정

최신 수정은 [사용자 실물 사진 대조](user-interior-photo-audit.md)에 정리했다. 양쪽 측면 내장판·긴 송풍구·중공 캡·후면 세로 그릴을 복원하고, 베드 평면 사진으로 앞쪽 축 쌍의 배치를 갱신했다. LED도 양쪽 상단 스트립으로 수정했다.

| 항목 | 이전 상태 | 수정 |
|---|---|---|
| 베드 지지부 | Z봉과 중심이 맞지 않는 박스형 받침과 일반 조절 손잡이 | 기존 Z봉 중심에 관통 구멍을 맞춘 캐리지, 가이드 부싱, 너트 플랜지, 연결 리브. 확인되지 않은 손잡이 제거 |
| 후면 | 새 커버 앞에 원본 필터 날개 14개가 남음 | 교체된 부품의 잔여 형상 제거 |
| 퍼지 와이퍼 | 단순 은색 판 | 공식 FAC209 사진의 어두운 하우징, 오목한 입구, 위쪽 패들 형태. 후면 사진의 좌우 해석 오류를 수정하여 정면 기준 중앙 리드스크류 왼쪽에 배치 |
| 내부 카메라 | 상부 앞쪽의 바깥을 향한 박스 | 공식 설치 사진에서 확인한 왼쪽 가니트리 아래 배치와 내부를 향한 렌즈 |
| LED | 밝은 색상만 있고 실제 발광 없음 | Blender emission 및 area light, USD RectLight, GLB emissive 재질 |

설치 위치·하우징 크기·구멍 치수는 `interior_dimensions.json`에 추정값으로 명시했다. Z봉 좌표를 물리 측정으로 확정한 것이 아니라, 기존 축 좌표와 부품 사이의 모델 내부 불일치를 고친 것이다. 이번 개정에서는 P2S 정비 사진을 참조 묶음과 Blender에서 제외하고, X2D 정기 정비·언박싱 사진과 X2D 설명서로 Z축 구조를 다시 대조했다. [Z축 엔드캡 상세](x2d-z-endcaps.md)에 근거와 치수 가정을 기록했다.

## 카메라 시점 확인

`render_interior_cameras.py`는 저장된 Blender 모델에서 세 가지 검토 시점으로 렌더한다. 물리 장비, 웹캠, 로봇 프로세스에 연결하지 않는다.

- [정면 RGB](../previews/interior/front-rgb.png), [정면 깊이 표시](../previews/interior/front-depth.png)
- [비스듬한 RGB](../previews/interior/oblique-rgb.png), [깊이 표시](../previews/interior/oblique-depth.png)
- [베드를 올린 RGB](../previews/interior/bed_raised-rgb.png), [깊이 표시](../previews/interior/bed_raised-depth.png)
- [카메라 위치·내부 파라미터·장비 자세](../previews/interior/cameras.json)

`*-depth-m.npy`는 **광학 좌표 +Z 방향 거리, float32, metre**다. 0은 교차점 없음이다. PNG는 표시용으로만 0.2–1.0 m를 명암으로 바꾼다. 깊이는 렌더 장면의 삼각형에 광선을 교차시켜 얻으며 유리 표면도 포함한다. 실제 RealSense의 IR 반사·유리 투과·구멍·노이즈를 재현한 센서 출력은 아니다. RGB와 깊이는 같은 투영·장비 자세를 쓴다.

카메라는 가상 검토용이다. 실제 D405/D555의 K·왜곡·hand-eye·월드 TF를 대입한 상태가 아니다. 조명 값 역시 실제 LED 광량·색온도·노출 측정값이 아니며, Blender W와 USD intensity는 같은 수치 단위로 간주하지 않는다. URDF는 기하·색상/alpha만 전달하므로 RViz에 물리 조명을 제공하지 않는다. 웹 미리보기는 공통 형상을 확인하는 용도이며 Blender/Isaac의 조명 결과와 같지 않다.

## 아직 남은 차이

- 이동하는 케이블 체인, PTFE 경로, 후면 배선은 2026-11-28 사용자 요청으로 이번 모델에서 제외했다. 로봇 카메라에서 보일 수 있으므로 시각 학습용 완성 판정을 막는 항목이다. 단순 고정 튜브를 달아 움직임과 어긋나게 만들지 않았다.
- 베드 표면의 실제 인쇄·사용 흔적·PEI 미세 질감, 수지 표면 거칠기·금속 반사, 유리 광학 특성은 아직 측정하지 않았다.
- 벽·캐리지·와이퍼 절대 치수와 간섭 여유는 실측 확인이 필요하다. 노즐 기준과 관절 범위는 이번에 바꾸지 않았다.
- 카메라 시점 RGB/깊이 파일이 나온다는 사실은 sim-to-real 성능 보장이 아니다. 향후 같은 장비 자세·같은 카메라 보정으로 촬영한 실제 영상과 실루엣·깊이·가림을 비교해야 한다.

## 재현

```bash
PYTHONPATH=/path/to/freecad/lib /path/to/freecad/bin/python rebuild_interior_parts.py
python build.py
python validate.py
python validate_interior.py
blender --background --factory-startup --threads 8 --python-exit-code 1 --python build_blender.py
blender --background --factory-startup --threads 8 --python-exit-code 1 --python render_interior_cameras.py
```

## 출처

- [X2D 히트베드 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-heatbed): 설치된 베드 지지부·배선 고정부.
- 사용자 제공 실물 사진 `20261128_205411.jpg`, `205420.jpg`: 최종 LED 위치와 측면 내장판. 이전 전면 가로 LED 해석은 폐기했다.
- [X2D 퍼지 와이퍼 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-purge-wiper): FAC209 부품 및 설치 사진.
- [X2D 라이브뷰 카메라 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-live-view-camera): 카메라 설치 방향.
- [X2D 정기 정비](https://wiki.bambulab.com/en/x2d/maintenance/periodic-maintenance): 상단 덮개, 리드스크류, 가이드, 바닥 베어링 설치 사진.
- [X2D 공식 설명서](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf), 인쇄쪽 139–140: 앞쪽 두 위치의 리드스크류·가이드 및 뒤쪽 중앙의 리드스크류만 있는 구조.
