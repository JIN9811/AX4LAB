# X2D Combo 조립 상태 사진 대조

2026-11-28. 이전 헤드 중심 수정 뒤에도 전체 제품과 시각적인 차이가 컸다. 이번에는 Bambu Lab의 완제품 안내 이미지, X2D 언박싱·정비 사진, AMS 2 Pro 부품 사진을 별도로 대조했다. 실물 프린터·로봇 및 실행 중인 환경은 변경하지 않는다.

## 확인된 차이와 수정

| 부분 | 이전 모델 | 이번 수정 | 근거 |
|---|---|---|---|
| 외함 | 청회색에 가깝게 표현 | 중성 차콜색으로 변경, 과도한 조명 감소 | 공식 X2D 전체 안내 이미지 |
| 디스플레이 | `Silver display frame` 이름 때문에 은색 재질 자동 지정 | 검은 베젤·검은 화면으로 명시 | X2D 언박싱 사진 73 |
| 문·측면창·AMS 덮개 | 회색 diffuse 표면에 alpha만 적용, 뿌연 플라스틱처럼 표시 | Blender/웹/GLB에서 투과·굴절 재질 적용 | 완제품·AMS 덮개 분해 사진 |
| AMS 급지기 4개 | 작은 사각 몸체와 일반 롤러 | 둥근 회색 모터 슬리브, 투명 메커니즘 덮개, 주황색 기어·스프링, 흰색 필라멘트 입구 | 공식 AMS feeder 사진 |
| AMS 잠금부·측면 | 사각 잠금 블록, 매끈한 측벽 | 원형 은색 탭, 전면 림, 측면 세로 홈 | 공식 AMS lid 사진 |
| 챔버 후면 | 작은 직사각 필터 박스 | 후면 히터 커버 윤곽, 하부 슬롯, 상단 퍼지 구멍과 배출구 | 공식 X2D chamber heater 교체 사진 |
| 보조 냉각부 | 단순 박스 | 기존 외곽 크기를 유지하면서 필릿·긴 출구 추가 | 공식 X2D 전체 안내 이미지 |
| 챔버 상단 | 생략 | 보이는 라이브뷰 카메라와 LED 스트립 추가 | 공식 X2D 전체 안내 이미지 |
| 색공간 | GLB/USD에 sRGB 숫자를 선형 값으로 전달 | 선형 변환 후 전달 | 파일 형식의 PBR 색공간에 맞춤 |

AMS 덮개 **반원형 자체는 실제 제품에도 존재**한다. 처음 육안으로 이를 오류로 의심했으나 공식 측면·분해 사진에서 확인되어 원래 곡면을 유지했다. 언박싱 23/24번 사진의 삼각형 구멍 프레임은 **AMS 운송 고정구**다. 베드 지지대로 오인해 추가하지 않았다.

## 아직 다른 부분

- 외함·문 개구부·힌지·상부 창과 AMS 기본 곡면은 비공식 원본 CAD다. 전체 공칭 치수는 맞지만 각 부품 치수의 실측 검증이 끝난 것은 아니다.
- 새 급지기·히터 커버의 절대 치수, 판 두께·필릿·위치는 사진 비례 추정이다. `assembly_dimensions.json`에 그 사실을 기록했다. 공식 이미지에서 구조가 확인됐다는 사실과 mm 단위 정밀도가 확보됐다는 주장은 다르다.
- 화면 UI·제품 인쇄·표면 텍스처·케이블/PTFE 전체 경로·숨겨진 기구는 실제 제품과 동일하지 않다. 베드 하부의 완전한 구조도 미복원 상태다.
- URDF에는 물리 기반 유리 재질이 없어 색상/alpha로 표시한다. USD는 `UsdPreviewSurface` fallback을 사용한다. Blender/웹/GLB와 픽셀 단위로 같은 렌더링을 보장하지 않는다.
- 동작 좌표와 충돌 메시 일관성 검증은 모델 자체 검사다. 이 결과만으로 근접 작업의 sim-to-real 정합이 완료됐다고 판단할 수 없다.

## 재현

`rebuild_assembly_parts.py`가 FreeCAD 솔리드와 링크 로컬 STEP/JSON을 생성한다. `model.py`가 기존 형상 중 명시된 25개 부품만 대체하고 새 34개 부품을 포함한다. `build.py`는 같은 입력에서 USD·URDF·GLB·웹용 데이터를 갱신하며, `build_blender.py`가 같은 입력으로 Blender 파일을 만든다. 노즐 기준, 헤드 XY·베드 Z·문·AMS 덮개 관절 계약은 유지했다.

```bash
PYTHONPATH=/path/to/freecad/lib /path/to/freecad/bin/python rebuild_assembly_parts.py
python build.py
python validate.py
blender --background --factory-startup --python-exit-code 1 --python build_blender.py
blender --background --factory-startup --threads 8 --python-exit-code 1 --python validate_blender.py
```

## 원본 자료

이미지와 원본 URL·SHA-256은 `sources/assembly-reference/index.json`에 보관한다. 이미지 저작권은 Bambu Lab에 있다.

- [X2D 공식 전체 안내](https://wiki.bambulab.com/en/x2d), [직접 이미지](https://wiki.bambulab.com/general/widgets/x2d_widget_image_ready.jpg)
- [X2D Combo 언박싱](https://wiki.bambulab.com/en/x2d/manual/unboxing-x2d-combo)
- [AMS 2 Pro 상·하부 커버 교체](https://wiki.bambulab.com/en/ams-2-pro/maintenance/replace-top-lid-bottom-cover)
- [AMS 2 Pro feeder 교체](https://wiki.bambulab.com/en/ams-2-pro/maintenance/replace-feeder-unit)
- [X2D 챔버 히터 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-chamber-heater-unit)

## 후속 내부 수정

카메라 관찰 요구에 따라 베드 캐리지, 잔여 필터 형상, 퍼지 와이퍼, 내부 카메라와 LED를 보완했다. 최신 변경과 제한은 [카메라용 내부 모델](interior-camera-model.md)을 따른다.
