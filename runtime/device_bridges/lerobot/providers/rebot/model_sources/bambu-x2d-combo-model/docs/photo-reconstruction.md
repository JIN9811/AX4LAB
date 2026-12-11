# X2D 공식 사진 기반 부품 복원

2026-11-28. 대상은 **Bambu Lab X2D Combo**다. 이전 출력은 비공식 CAD의 내부 단순 형상을 충분히 검토하지 않은 채 옮겼다. 이번 수정은 X2D 공식 정비 사진에서 확인되는 구조 차이를 교정한다. 사진으로 복원한 형상을 제조사 설계 CAD나 실측 인증 치수로 표시하지 않는다.

## 무엇을 바꿨나

| 대상 | 수정 전 | 수정 후 | 직접 근거 |
|---|---|---|---|
| X축 가이드 | 동일 높이, Y 방향으로 떨어진 두 봉 | 같은 Y에서 수직으로 쌓인 봉, 관통 구멍이 있는 캐리지 | [X2D XY 벨트 정비 사진](https://wiki.bambulab.com/en/x2d/maintenance/replace-xy-belt), 아래 헤드 정비 사진 |
| 전면 커버 FAE053 | 짧은 단순 커버 | SKU 사진 외곽선, 팬 개구부·림·임펠러, 상부 은색 테두리, 하부 이음선·노치 | [X2D 헤드 하우징 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-toolhead-housing), [FAE053 사진](https://public-cdn.bblmw.com/wiki/new/x2d/sku_pics/fae053.png) |
| 후면 커버 FAE054 | 단순 덮개 | SKU 사진 외곽선, 상부 긴 구멍, 12×10 실제 관통 구멍 | [FAE054 사진](https://public-cdn.bblmw.com/wiki/new/x2d/sku_pics/fae054.png) |
| 상부·내부 헤드 | 단순 덩어리 | PTFE 입구, 가이드 베어링 보어, 기판·방열핀·커넥터의 보이는 배치 | [FAE055 사진](https://public-cdn.bblmw.com/wiki/new/x2d/sku_pics/fae055.png), [카메라 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-toolhead-camera) |
| 핫엔드 | 단순 노즐 | 2개 노즐·실리콘 삭스·히트브레이크·방열핀, 좌우 냉각팬, 카메라 외형 | [핫엔드 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-hotend-and-silicone-sock), [핫엔드 냉각팬 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-cooling-fan-for-hotend) |
| 히트베드 FAC219 | 단순 판 | 둥근 모서리, 4개 체결 구멍, 하부 층·지지부·조절 노브·후면 케이블 출구 | [X2D 히트베드 교체](https://wiki.bambulab.com/en/x2d/maintenance/replace-heatbed) |

공식 Studio 출력판 메시, 노즐 기준 좌표, 헤드 XY·베드 Z·문·AMS 관절 계약은 유지한다. 바뀐 표면은 미리보기뿐 아니라 USD와 URDF 충돌 메시에도 함께 반영한다. 팬 날개·기판 커넥터 같은 작은 장식 부품은 충돌에서 제외한다. 전면 커버/후면 타공은 실제 빈 공간을 가진 솔리드이며 검은 점이나 텍스처로만 표시하지 않는다.

## 치수의 신뢰 수준

1. 외함·출력 영역·공식 Studio 판 형상 및 기존 간접 노즐 기준은 `parameters.json`, `docs/dimension-chain.md`에 따로 기록돼 있다.
2. 전면·후면 외곽선은 `sources/photo-profiles.json`에 보존한다. 공식 PNG의 어두운 제품 영역 중 최대 외곽선을 추출하고 4 px 허용 오차로 다각형화했다. 원본 SHA-256, 추출 영역과 정규화 좌표를 함께 기록했다.
3. FAE053 사진의 높이/폭은 약 1.683이다. **폭 57 mm는 미실측 기준 축척**이며 제조사 치수가 아니다. 이 축척에서 높이는 95.91 mm다. 투시 왜곡 보정이나 실제 공차 측정이 수행된 값이 아니다.
4. 봉의 수직 배치는 사진으로 확인했지만 지름 8.8 mm·중심 간격 50 mm는 미실측 축척값이다. 팬 지름·판 두께·필릿·부품 내부 간격 역시 `photo_dimensions.json`에 미실측임을 명시했다.
5. 커버를 벗겼을 때 보이는 기판과 방열판은 위치 관계를 표현한 단순 복원이다. 전자부품의 완전한 PCB CAD는 아니다. PTFE는 입구의 짧은 구간만 표현하며 호스 전체의 실제 변형 경로는 구현하지 않았다.

기존 외함과 AMS 기본 형상도 여전히 사진 기반 비공식 CAD다. 좌우 외함의 상부 창은 공식 FAS079/FAS080 부품 사진에서도 확인되어 유지했다. 이후 [조립 상태 대조](assembly-photo-audit.md)에서 급지기와 챔버 커버의 보이는 형상을 추가했다. 챔버 덕트의 정확한 깊이·장착 기준, 리드스크루 나사산·피치, 노즐 전환 리프트·커터·flow blocker 작동은 정밀 복원하지 않았다.

## 파일과 재생성

- `rebuild_photo_parts.py`: FreeCAD 솔리드 생성과 관통 구멍 절삭.
- `photo_dimensions.json`: 사진 복원용 축척 및 가정.
- `sources/photo-profiles.json`: 공식 커버 이미지 외곽선·출처·해시.
- `sources/official-reference/`: 사용한 공식 부품 사진 4장과 조사한 이미지 URL/해시 목록. 사진 저작권은 Bambu Lab에 있다.
- `sources/photo-reconstruction/*.json`: 일반 빌드에서 사용하는 링크별 로컬 좌표 메시.
- `sources/photo-reconstruction/*_local.step`: 수정 부품만 담은 링크별 로컬 STEP. 전체 조립체 STEP이 아니며 링크 원점을 적용해야 조립 위치가 된다.

```bash
# FreeCAD 1.0 Python 환경. lib 경로는 설치 위치에 맞춘다.
PYTHONPATH=/path/to/freecad/lib /path/to/freecad/bin/python rebuild_photo_parts.py
python build.py
python validate_photo_geometry.py
python validate.py
```

일반 `build.py`는 보존된 메시를 읽으므로 FreeCAD 없이 실행할 수 있다. UI의 `헤드 앞`, `헤드 뒤`, `베드`는 해당 가동부만 확대하며, `헤드 커버`를 끄면 내부를 볼 수 있다. 실물 프린터 제어가 아닌 모델 자세 변경이다.

## 검증의 의미

`validate_photo_geometry.py`는 이번에 발견한 수평 봉 오류·짧은 커버 비율을 회귀 검사하고 기존 노즐 원점 유지 여부를 확인한다. FreeCAD 생성 단계는 모든 솔리드의 유효성을 검사한다. `validate.py`, MoveIt FCL, Isaac PhysX 점검은 새 표면과 가동 좌표가 엔진에서 같은 상태로 반영되는지 확인한다.

이 검증은 시뮬레이션 파일의 일관성 검증이다. 실물과의 잔차가 측정된 것은 아니므로 **근접 로봇 작업에 필요한 실측 정합까지 끝났다는 의미가 아니다.**
