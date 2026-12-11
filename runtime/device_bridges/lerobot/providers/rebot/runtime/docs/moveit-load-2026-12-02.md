# MoveIt 부하 측정 (2026-12-02, 대기 상태)

5초 pidstat 표본, 코어 하나=100% 기준: RViz 83.2%, 탐색 Python79.2%,
MoveGroup5.6%, 상주 파지 플래너1.6%, D555추적25.6%. RViz 메인 스레드79.7%이며
RSS약12.3GiB, 대부분 anonymous/private 메모리다. NVIDIA GLX 드라이버를 사용하고 있다.
20 CPU스레드, available RAM약73GiB여서 전체 RAM고갈로 단정할 수 없다.

탐색 워커는 시편 우클릭 표시를 갱신하려고 tools/specimen_reset.py에서 1초마다
WORLD_OBJECT_GEOMETRY+ROBOT_STATE_ATTACHED_OBJECTS 전체를 요청한다. 이 응답은
16,254,729바이트이고 읽기 표본은1.20초였다. 프린터 고정메시가 각189,856삼각형,
베드 각22,827삼각형 등 장비 전체를 시편 조회에도 역직렬화한다. 높은 대기 CPU의
명확한 불필요 처리 경로다. 시편 데이터만 유지하는 구독/가벼운 이름 조회로 대체할 수 있다.

같은5초 동안 D555표시26회·합계135KB·최대113점, planning_scene20회·49KB,
전체 메시 재전송0회, D405마커 재전송0회, MTC solution0회였다. 현재 대기 부하는
대량 점군을 매번 RViz로 전송하는 상황은 아니다. RViz60fps 설정과 큰 장면/보유
메모리가 표시 부담 후보이며, 메모리 누수 여부는 이 단일 표본만으로 확정하지 않는다.

설정 최적화는 이 분석에서 수행하지 않았다. 별도 사용자 요청으로 OMPL추가10mm만0으로 변경했다.
측정 원본: .runtime/task-console/moveit-load-processes.txt, moveit-load-rviz-threads.txt,
moveit-load-topics.json.

## 후속 적용: 표시·메모리 경량화

- RViz 설정 8개를 60→30 fps로 맞췄다. 완료된 실제 작업의 계획 표시와 네이티브 계획 캐시를 해제한다. 계획 전용·실패·일시정지 결과는 확인할 수 있도록 유지한다.
- 시편 표시는 전체 장면의 1초 주기 조회 대신 `/monitored_planning_scene` 변경분과 시편 형상만 보관한다. 전체 snapshot은 초기화·MoveGroup 재접속 때만 받는다. 초기화 중 변경분은 최대64개이며 넘치면 재동기화한다. 만료된 ROS 요청도 제거한다.
- 표시 콜백은 실행 명령 잠금을 기다리지 않는다. 장면 캐시 잠금을 분리하여 ROS 응답 콜백의 실행 스레드를 고갈시키지 않는다.
- 프린터 베드 갱신은 변경된 베드의 MOVE만 보낸다. 메시와 고정 장비는 재전송하지 않으며, 누락된 객체는 ADD로 복원한다. 움직임 보간은 유지하고 정지 TF는 1초 heartbeat로 줄였다.

탐색 워커의 한 측정 구간 CPU는 코어 하나 기준84.6%→17.8%였다. 전체 scene 표본은 약16.25MB이고 시편이 없는 compact 표본은249바이트였다. 시편이 존재하면 실제 시편 형상만큼 증가한다. RViz RSS는 재시작 직후12.55GiB→3.58GiB였지만, 이후 사용자가 실제 작업을 실행하여 전후 부하 조건이 다르다. 이 수치만으로 RViz CPU 개선이나 모든 메모리 누수 해결을 주장하지 않는다.

Python 회귀180개 통과, RViz 완료 표시 정리 Qt 검사 통과, RViz·네이티브 실행기 빌드 성공. 모터 owner/MoveGroup을 유지하고 표시·탐색·저울 scene 프로세스에 적용했다. 자료: `.runtime/task-console/lightweight-displays-20261202/`.

최종 5초 대기 표본: 탐색15.8%, RViz63.8%, MoveGroup5.8% (코어 하나=100%). RViz RSS5.73GiB, 탐색291MiB. 실제 실행 후 실패 표시를 유지한 상태이므로 성공 완료 표시 정리의 실물 반복 효과는 별도 관찰 대상이다. `process-final.json` 참조.
