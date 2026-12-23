# Bambu Lab X2D 위치 수신 조사

조사일: 2026-11-28. 대상: 순정 X2D의 헤드 X/Y와 베드 Z를 MoveIt·Isaac 디지털 트윈에 반영하는 방법.

## 결론

**LAN MQTT로 출력 상태를 읽는 경로는 확인했지만, 순정 X2D의 실제 헤드 X/Y·베드 Z를 연속 수신하는 공개 인터페이스는 확인하지 못했다.** 현재 자료로는 자동 실측 동기화가 지원된다고 약속할 수 없다. 홈 상태, 층 번호, 명령 전송 성공, 슬라이서의 좌표는 실제 축 위치와 구별해야 한다.

현실적인 다음 단계는 **읽기 전용 MQTT 상태 수집기 + 위치 품질 표시**다. 좌표는 처음부터 `unknown`으로 두고, 검증된 위치 필드를 실제 장비에서 발견하거나 별도 시각 측정이 준비될 때만 연결한다. 명령·G-code 기반 재생은 `estimated` 시뮬레이션으로 제공할 수 있다. 이 문서는 구현 제안이며 수집기를 설치하거나 프린터에 접속한 결과가 아니다.

## 조사 범위와 증거 수준

- 로컬 공식 BambuStudio 소스: `/home/jin/bambustudio-build/BambuStudio`, 커밋 `3f126b717ed1f10fee0f32f05ed9731808d0c8bb`. 아래 인용한 네 파일에 로컬 변경이 없음을 확인했다.
- 공식 X2D 매뉴얼 v1.0, 2026.05, 적용 펌웨어 `01.01.00.00`; 공식 Bambu 발표; 원본 연동 저장소와 이슈를 읽었다.
- 공개 샘플은 특정 시점·장비의 관측이다. 샘플에 필드가 없다는 사실만으로 모든 X2D 펌웨어에 숨겨진 기능이 없다고 단정하지 않는다.
- 사용자 프린터의 펌웨어·설정·패킷을 확인하지 않았다. 네트워크 검색, 프린터 접속, MQTT publish, G-code, 홈 이동, 모터 동작, 재시작, 설정 변경은 수행하지 않았다.

## 경로별 판정

| 경로 | 확인된 내용 | 실제 XY/Z 동기화 판정 |
| --- | --- | --- |
| LAN MQTT `device/{serial}/report` | 인증된 상태 수신 경로와 X2D 공개 패킷 존재 | 상태 수집에 적합. X2D 연속 좌표 필드는 미확인 |
| `home_flag` | 축 홈 관련 비트 파싱 | 좌표가 아니며 0 mm로 변환하면 안 됨 |
| 새 MQTT 축 제어 | `fun` bit 38에 따라 `xyz_ctrl` 전송 | 제어 가능성의 증거. 위치 피드백의 증거가 아님 |
| `M114` | raw G-code 전송 통로는 존재 | X2D에서 XYZ 응답이 돌아오는 검증된 경로 미확인 |
| `mc_print.push_info` | 일부 펌웨어의 텍스트 로그 예시 존재 | 조사 후보. X2D의 `M114` 응답·주기·좌표 의미 미확인 |
| FTPS·저장된 로그 | 파일 접근 경로 존재 | 실시간 위치 API로 사용할 근거 없음 |
| Bambu Connect | 공식 제어·파일 전달 통합 경로 | 공개된 XYZ 스트림 API 계약 미확인 |
| G-code·명령 이력 | 명령 좌표와 시간에 따른 위치 추정 가능 | `estimated`; 실제 장비가 그 위치에 있다는 증거 아님 |
| 층 번호 | 출력 진행 정보 | 명목 출력 높이 추정에 한정. 베드 실제 높이 아님 |
| 카메라·외부 센서 | X2D 카메라 존재. 별도 측정 설계 가능 | 검증 전 `estimated_vision`; 프린터 엔코더 값 아님 |

## 1. 공식 Studio에서 확인한 축 상태와 제어

[`DevAxis.cpp:9–17`](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/src/slic3r/GUI/DeviceCore/DevAxis.cpp#L9-L17)는 `home_flag`와 `fun`의 bit 32·38을 읽는다. 이 함수에는 X/Y/Z 실수 좌표 파싱이 없다. bit 32는 MQTT 홈 제어, bit 38은 MQTT 축 제어 지원 여부다.

[`DevAxis.h:16–18, 34–36`](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/src/slic3r/GUI/DeviceCore/DevAxis.h#L16-L36)는 X/Y/Z에 낮은 3비트를 사용한다. 특히 `home_flag == 0`이면 세 getter가 모두 true를 반환하는 호환 처리도 있다. 따라서 이 API 이름의 “AtHome”을 현재 물리 좌표가 홈점이라는 뜻으로 확대 해석하면 안 된다. 필드 미수신 상태를 true로 초기화하는 동작도 디지털 트윈에는 복사하지 않는다.

[`DevAxisCtrl.cpp:22–37`](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/src/slic3r/GUI/DeviceCore/DevAxisCtrl.cpp#L22-L37)의 실제 wire command는 **`xyz_ctrl`**이다. `axis`, `dir`, coarse/fine용 `mode`, `sequence_id`를 보낸다. 내부 멤버 이름인 `mqtt_axis_ctrl`을 수신 위치 필드나 실제 명령명 `axis_ctrl`로 혼동하지 않는다. 이 분기에는 위치 수신이나 완료 좌표 확인이 없다.

## 2. X2D MQTT 샘플과 원본 연동 프로젝트

[ioBroker.bambulab #258](https://github.com/DrozmotiX/ioBroker.bambulab/issues/258)는 X2D 소유자가 2026-04-30에 올린 원본 MQTT 상태 샘플이다. `home_flag`, `fun`, `layer_num`, `3D.layer_num`, `gcode_state`, 노즐·베드 온도와 카메라 상태는 보이지만, 헤드 X/Y·베드 Z의 명확한 연속 좌표 필드는 보이지 않는다. 해당 샘플은 출력 완료 상태의 한 스냅샷이므로, 이동 중·다른 펌웨어에서도 없다는 증명은 아니다.

[ha-bambulab discussion #544](https://github.com/greghesp/ha-bambulab/discussions/544)에서 유지관리자는 G-code 다운로드는 가능하지만 MQTT를 통한 실시간 G-code 위치 추적은 불가능하고 층 번호를 받는다고 답했다. 이는 2024년 답변이므로 최신 X2D의 단독 근거로 쓰지 않고, 위 X2D 샘플·공식 소스와 함께 판단했다.

로컬 연결의 일반 형식은 TLS MQTT 8883, 사용자 `bblp`, 비밀번호는 장비 LAN access code, 구독 토픽은 `device/{serial}/report`다. 이는 공식 안정 API 규격이 아니라 원본 연동 구현·프로토콜 조사에서 확인한 형식이다. [OpenBambuAPI transport/topics](https://github.com/Doridian/OpenBambuAPI/blob/cc383a2c96576a9f53391c879acfb8dca5c534e4/mqtt.md#L20-L45), [ha-bambulab 인증](https://github.com/greghesp/ha-bambulab/blob/ceba50db981618c7bbe8b73d93c292fc48532308/custom_components/bambu_lab/pybambu/bambu_client.py#L574-L577), [구독 구현](https://github.com/greghesp/ha-bambulab/blob/ceba50db981618c7bbe8b73d93c292fc48532308/custom_components/bambu_lab/pybambu/bambu_client.py#L791-L798).

## 3. `M114`, Developer Mode, 로그

Studio는 [`DeviceManager.cpp:3717–3722`](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/src/slic3r/GUI/DeviceManager.cpp#L3717-L3722)에서 raw G-code를 `gcode_line`으로 보낸다. 그러나 [`3493–3500`](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/src/slic3r/GUI/DeviceManager.cpp#L3493-L3500)의 응답 처리는 ACK 기록이며 XYZ 파싱이 아니다. **G-code를 전송할 수 있다는 사실은 `M114` 출력이 MQTT로 반환된다는 뜻이 아니다.** 이번 조사에서는 X2D stock firmware에서 사용할 수 있는 `M114` 응답 필드·토픽·예제를 찾지 못했다.

원본 OpenBambuAPI에는 [`mc_print.push_info`](https://github.com/Doridian/OpenBambuAPI/blob/cc383a2c96576a9f53391c879acfb8dca5c534e4/mqtt.md#L1105-L1117) 텍스트 로그 경로가 있다. 예시는 팬 G-code 처리 로그이며 X2D 위치 보고 예시는 아니다. 후속 읽기 전용 패킷 조사에서는 `print` 객체뿐 아니라 이 메시지도 보존할 가치가 있다. 단순 `result=success`나 입력 명령 echo를 좌표·실행 완료·엔코더 측정으로 해석하지 않는다.

X2D 공식 매뉴얼 p.100–101은 LAN Only와 Developer Mode를 설명한다. Developer Mode는 서드파티 제어·데이터 처리 접근을 허용하는 설정이지, 새로운 XYZ 텔레메트리 필드를 제공한다는 약속이 아니다. [X2D 매뉴얼](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf#page=101). Bambu의 [공식 개발자 모드 안내 발표](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/)도 MQTT·영상·FTP 접근과 해당 프로토콜의 공식 지원 제한을 설명한다. 구독만을 위해 Developer Mode가 항상 필수라고 일반화하지 말고 X2D 펌웨어·현재 설정별로 확인해야 한다.

FTPS는 파일 전달 수단이다. [ha-bambulab의 FTPS 구현](https://github.com/greghesp/ha-bambulab/blob/ceba50db981618c7bbe8b73d93c292fc48532308/custom_components/bambu_lab/pybambu/bambu_client.py#L859-L864)은 990 포트와 LAN access code를 사용한다. [mcp-bambu 원본 프로젝트](https://github.com/billford/mcp-bambu#findings-that-cost-real-time--do-not-re-derive-them)는 자기 P1S의 프린터 로그가 암호화되어 있다고 보고한다. 이것을 X2D의 모든 로그 형식에 일반화하지 않는다. X2D에서 읽을 수 있는 파일이 있더라도 연속 XYZ, 측정 시각, 갱신 주기·지연이 확인되기 전에는 실시간 위치원으로 채택할 수 없다. Studio PC 로그와 프린터 내부 로그 역시 별개다.

## 4. Bambu Connect가 위치 API를 제공하는가

Bambu의 [공식 인증 제어 발표](https://blog.bambulab.com/firmware-update-introducing-new-authorization-control-system-2/)는 MQTT 상태 전달을 제어 권한과 구별하고, Bambu Connect를 파일 전달·제어 통합 경로로 안내한다. 같은 글에 모니터링 예시로 “position”이 언급되지만, 축별 필드명·단위·주기·시각·측정 방식은 제공하지 않는다. **이 한 단어만으로 X2D XYZ 스트림 지원을 입증할 수 없다.**

이번에 열람 가능한 공개 자료에서는 Connect의 범용 `get_position` 또는 XYZ subscription 계약을 찾지 못했다. [Connect wiki](https://wiki.bambulab.com/en/software/bambu-connect)는 조사 도구에서 본문 접근이 실패했으므로 미열람 범위로 남긴다. 별도 파트너 API가 존재할 가능성까지 부정하지 않는다. 필요하면 공식 파트너 문서에서 X2D의 축 좌표, 갱신 주기, 논리 좌표와 측정 좌표의 구분을 확인해야 한다. 문의나 계정 연결은 실행하지 않았다.

## 5. 추정으로 가능한 범위

**명령 추적:** 원본 [bambu-cuts `head_tracker.py:1–17`](https://github.com/unrelatedlabs/bambu-cuts/blob/93e6527af5f7410e3af74415208bc308bc7d0eda/bambucuts/head_tracker.py#L1-L17)는 전송 G-code를 시뮬레이션하여 좌표를 추적한다고 명시한다. [`simulate`:83–91](https://github.com/unrelatedlabs/bambu-cuts/blob/93e6527af5f7410e3af74415208bc308bc7d0eda/bambucuts/head_tracker.py#L83-L91)는 시간 추정에서 가속도를 생략하며, [`reset`:238–246](https://github.com/unrelatedlabs/bambu-cuts/blob/93e6527af5f7410e3af74415208bc308bc7d0eda/bambucuts/head_tracker.py#L238-L246)은 재연결 후 불확실 상태로 만든다. 이런 구현은 시각화 참고가 된다. 해당 프로젝트가 이름 붙인 `position`도 센서 측정이 아니므로 이 트윈에서는 `estimated_command`로 표시한다.

추정기의 전제는 초기 기준점·좌표 모드·노즐 오프셋·모든 실행 명령을 아는 것이다. 다른 클라이언트와 화면 조그, 펌웨어 내부 이동, 누락된 메시지, 큐 지연·실패, 전원 꺼진 상태의 수동 이동이 있으면 그 전제가 깨진다. `G92`로 논리 좌표를 지정한 사실만으로 물리 위치가 관측됐다고 보지 않는다. 홈 명령 전송·ACK만으로 모든 축을 0으로 초기화하지 않는다.

**층 기반 높이:** 층 번호와 해당 출력 파일의 레이어 높이로 명목 출력 높이는 추정할 수 있다. 그러나 X2D 공식 매뉴얼 p.100은 **노즐 교체 때 베드가 4 mm 위·아래로 이동**한다고 명시한다. 따라서 레이어 높이만으로 베드의 순간 Z를 알 수 없다. [X2D 매뉴얼 p.100](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf#page=101). 층 번호 기반 값은 `estimated_layer`로만 보관하고, X/Y는 그대로 `unknown`이다.

**영상 기반 측정 제안:** X2D의 챔버 전면 왼쪽에는 1920×1080, 30 fps 카메라가 있다. 이 수치는 카메라 사양이며 클라이언트가 같은 주기·지연으로 영상을 받는다는 보장은 아니다. [X2D 매뉴얼 p.97](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf#page=98). 외부 고정 카메라 또는 접근 가능한 내장 영상을 교정하고, 헤드 특징점과 베드 모서리·기준 마커를 추적하는 방법을 제안한다. 관측 오차와 가림·프레임 지연을 측정해야 하며 X2D용 완성 솔루션을 이번에 검증한 것은 아니다. 로봇 접근 판단에 쓸 수준이 필요하면 정지 상태의 독립 실측과 비교해야 한다.

## 6. 권장 수신 구조

아래는 이번 조사에 따른 **설계 제안**이다.

```text
사용자가 지정한 X2D 주소·시리얼·LAN 자격정보
    → TLS MQTT report 전용 구독
    → 원본 메시지 + 수신 시각 보존
    → 모델·펌웨어별 필드 파서 / 부분 갱신 병합
    → 축별 값·출처·신선도·불확실성 검증
    → 시각화용 추정 상태 / 실측 상태를 분리
    → MoveIt·Isaac 어댑터
```

1. **기본 수신기는 publish 기능 없이 구독만 한다.** 명시된 단일 주소를 사용하고 자동 장비 검색을 하지 않는다. 기존 ha-bambulab 클라이언트는 연결 시 `GET_VERSION`·`PUSH_ALL`도 전송하므로 그 초기화 흐름 전체를 그대로 가져오면 순수 구독이 아니다. [초기화 코드](https://github.com/greghesp/ha-bambulab/blob/ceba50db981618c7bbe8b73d93c292fc48532308/custom_components/bambu_lab/pybambu/bambu_client.py#L587-L590).
2. **부분 갱신에서 필드 생략은 0이 아니다.** 원본 구조를 유지하여 병합하고, 마지막 유효 값의 시각을 축별로 관리한다. OpenBambuAPI도 기종에 따라 전체·부분 상태 보고가 다름을 기술한다. [보고 동작](https://github.com/Doridian/OpenBambuAPI/blob/cc383a2c96576a9f53391c879acfb8dca5c534e4/mqtt.md#L1095-L1103). X2D 배열·부분 갱신 규칙은 실제 수신 자료로 별도 확인한다.
3. **상태 신선도와 위치 신선도를 분리한다.** 온도 메시지가 들어왔다고 오래된 좌표의 시각을 갱신하지 않는다. `received_at`, 가능하면 장비 측 `sample_at`, `age_ms`, `connection_epoch`, `firmware`를 보존한다. 시각이 없는 메시지를 수신한 시각은 측정 시각과 동일하지 않다.
4. **위치 필드가 발견되어도 의미를 검증한다.** 단위·부호·좌표계·기준점·갱신 주기, 정지/이동/출력/노즐 전환/재연결에서의 의미를 확인한다. 펌웨어 내부 목표 좌표인지, 실행 중 논리 좌표인지, 독립 센서 측정인지 구별한다.
5. **신뢰도가 없으면 관절 상태를 위조하지 않는다.** `unknown`을 0으로 변환하거나 viewer의 기본 자세를 실측 `/joint_states`처럼 배포하지 않는다. 마지막 알려진 자세를 그림에 남길 경우 `stale` 표시와 원래 타임스탬프를 유지한다. 제어·충돌 판단에는 별도 유효성 게이트를 둔다.

권장 상태 계약 예시:

```json
{
  "schema": "x2d-axis-observation-v1",
  "connected": false,
  "source": "none",
  "firmware": null,
  "received_at": null,
  "axes": {
    "x": {"value_mm": null, "quality": "unknown", "sample_at": null},
    "y": {"value_mm": null, "quality": "unknown", "sample_at": null},
    "z": {"value_mm": null, "quality": "unknown", "sample_at": null}
  },
  "homed": {"x": null, "y": null, "z": null},
  "home_flag_raw": null
}
```

`quality`는 최소 `unknown`, `reported_logical`, `measured_external`, `estimated_command`, `estimated_layer`, `estimated_vision`, `stale`을 구별한다. 어떤 MQTT 숫자가 발견되었다는 이유만으로 `measured_encoder`를 부여하지 않는다. JSON의 `null`은 어댑터 단계에서 실측 관절 발행을 보류하는 상태이며, 숫자 0이나 관절 NaN으로 무조건 전달하는 규칙이 아니다.

현재 모델에는 `x2d_head_x`, `x2d_head_y`, `x2d_bed_down` 관절이 있다. 마지막 관절은 아래 방향을 양수로 정의한다. 실제 수신 좌표를 연결할 때는 mm→m 변환과 별도로 기준점·부호·오프셋을 교정해야 한다. 프린터의 논리 Z를 그대로 world Z나 베드 이동량에 대입하지 않는다. 이 관절 매핑은 모델이 수정되면 함께 확인한다.

## 7. 연결 전에 필요한 정보와 남은 확인

- X2D의 실제 펌웨어 버전, LAN Only/Developer Mode 현재 상태.
- 사용자 지정 LAN IP 또는 호스트명, 프린터 시리얼, LAN access code. 실제 값은 이 문서·소스·로그에 기록하지 않는다.
- TLS 검증 방법. 원본 ha-bambulab은 로컬 인증서 저장소를 사용하는 경로도 제공하므로, 검증 무효화를 기본으로 삼을 필요가 없다. [인증서 컨텍스트](https://github.com/greghesp/ha-bambulab/blob/ceba50db981618c7bbe8b73d93c292fc48532308/custom_components/bambu_lab/pybambu/bambu_client.py#L988-L1004).
- 프린터가 이미 정상적으로 사용되는 동안 수집한 report 샘플. 최초 검증은 수집기 자체가 동작 명령을 만들지 않는 방식으로 한다. 필요한 전체 상태 조회는 엄밀히는 publish이므로 구독 전용과 분리해 명시한다.
- 처음 확인할 질문은 “현재 펌웨어가 좌표를 보내는가”다. 없으면 카메라·외부 측정 또는 `estimated` 표시 중 필요한 정확도에 맞는 경로를 선택한다. `M114` 시험은 이번에 하지 않았으며 별도 실험 범위다.

현재 전달 가능한 결과는 **수신 경로와 한계에 대한 근거 있는 설계**다. **실제 X2D 위치 동기화는 아직 연결·검증되지 않았다.**
