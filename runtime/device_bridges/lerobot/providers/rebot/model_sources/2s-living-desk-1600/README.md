# 2S Living Desk 1600 · White / Birch Edge

프린터와 독립된 정적 책상 모델. 사용자 제품 사진과 실측 치수를 기준으로 작성했다.

| 항목 | 값 | 근거 |
|---|---:|---|
| 상판 폭 × 깊이 | 1600 × 600 mm | 제품 이미지 31110 |
| 상판 두께 | 18 mm | 제품 이미지 및 사용자 확인 |
| 바닥 → 상판 하부 | 730 mm | 사용자 실측 |
| 바닥 → 상판 상부 | 748 mm | 730 + 18 |
| 다리 파이프 외경 | 40 mm | 사용자 실측 |
| 끝선 → 다리 원의 바깥면 | X/Y 각각 11 mm | 사용자 실측 |
| 끝선 → 다리 중심 | X/Y 각각 31 mm | 11 + 40/2 |
| 다리 중심 | X ±769, Y ±269 mm | 상판 중심 기준 |

흰 상판, 자작엣지 색상의 단면, 둥근 코너, 4개 원형 파이프 다리, 하부 양끝 Y자 프레임, 뒤쪽 케이블 홈, 수납 바스켓과 고정부를 포함한다. 앞쪽 모서리는 일직선이며 케이블 홈은 뒤쪽이다.

코너 반경·프레임 단면·Y 분기점·케이블 홈 및 수납함 크기·파이프 두께·나사·발캡은 사진 비례 추정이다. `parameters.json`에 실측/제품표기/추정 값을 구분했다. 엣지의 층무늬는 외관 표현이며 실제 자작 원목이나 합판 적층 수를 확정한 것이 아니다. 하중 한도·강성·마찰·질량은 검증하지 않았다.

## 파일과 좌표

- `exports/desk_1600.blend`: 부품별 편집 가능 Blender 모델, 충돌 표면은 숨김.
- `exports/desk_1600.FCStd`, `.step`: mm CAD 형상.
- `exports/desk_1600.usda`, `.usdc`: Z-up, metres, 정적 충돌 표면.
- `exports/desk_1600.urdf` + `exports/meshes/`: Z-up, metres, 독립 책상 및 상판 기준 프레임.
- `exports/desk_1600.glb`: glTF 규약 Y-up, metres.
- `scene.json`: 웹·파생 출력 공통 Z-up 메시.

원점은 상판 중심 바로 아래 바닥이다. +X는 폭 방향 오른쪽, +Y는 뒤쪽 케이블 홈, +Z는 위쪽. 상판 기준점 `(0,0,0.748)` m. 시각 형상 51개, 충돌 형상 25개. 상판 충돌 메시에도 뒤쪽 홈과 둥근 코너를 반영한다. USD는 고정 가구이며 동역학 실험용 강성·하중 모델은 아니다.

## 보기 / 재생성

```bash
# 이 폴더에서 독립 미리보기
python3 -m http.server 8796 --bind 127.0.0.1
# http://127.0.0.1:8796/
```

CAD 생성기는 FreeCAD + numpy + trimesh + usd-core 환경에서 `python build.py`로 실행한다. 현재 워크스테이션에서는 작업공간 루트에서:

```bash
PYTHONPATH=work/x2d-model-tools/freecad-env/lib:work/usd-model-deps:work/utm-emergency-asset/deps \
work/x2d-model-tools/freecad-env/bin/python outputs/2s-living-desk-1600/build.py
```

Blender 재생성은 `../ax4lab-workcell/build_blender.py --desk-only` 경로가 공통 메시를 사용한다. 기존 `.blend`는 별도 의존성 없이 열린다.

## 출처

제품: 투에스리빙 다용도 데스크 컴퓨터 책상, 화이트+자작엣지, 1600.

- [사용자 지정 제품](https://www.coupang.com/vp/products/8475828155?itemId=24527781251&vendorItemId=91540620679)
- 사용자 제공 제품 사진 31110 / 31112 / 31114 / 31116 / 31118 / 31120 / 31122 / 31124 / 31126 및 실제 설치 사진. `sources/index.json`에 원본 파일 해시 기록.
- 2026-11-29 사용자 실측: 다리 외경40, 외곽 여유11/11, 상판18, 상판 하부높이730mm.

사진은 로컬 모델링 참조이며 공개 재배포 권한을 뜻하지 않는다. 웹 UI는 제품 사진을 텍스처로 사용하지 않는다.
