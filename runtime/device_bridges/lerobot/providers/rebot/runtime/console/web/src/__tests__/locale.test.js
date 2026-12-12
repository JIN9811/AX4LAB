import {it,expect} from 'vitest';
import {displayLabel,EN,localizeMessage,translate} from '../locale';

it('shows English for shipped labels and archived task titles without changing custom text',()=>{
 expect(Object.values(EN).filter(label=>/[가-힣]/.test(label))).toEqual([]);
 expect(displayLabel('오른팔 · 프린터 → 저울 → UTM')).toBe('Right arm · Printer → Scale → UTM');
 expect(displayLabel('오른쪽 프린터 · D405 스캔 자세')).toBe('Right printer · D405 scan pose');
 expect(displayLabel('Specimen #7')).toBe('Specimen #7');
 expect(displayLabel('사용자 지정 7')).toBe('사용자 지정 7');
});
it('translates machine messages while preserving interpolated user names and raw unknown diagnostics',()=>{
 expect(localizeMessage('ko','Saved: Save')).toBe('저장 완료: Save');
 expect(localizeMessage('ko','Recording status unavailable or stale.')).toBe('기록 상태가 없거나 응답이 오래되었습니다.');
 expect(translate('en','“{name}” 저장 · 리비전 {revision}',{name:'저장',revision:4})).toBe('Saved “저장” · revision 4');
 expect(localizeMessage('en','Vendor 0xD34: channel 12')).toBe('Vendor 0xD34: channel 12');
 expect(localizeMessage('en','제어기가 HOLD 상태입니다. 복구하면 현재 자세를 유지한 채 실행 대기로 돌아갑니다.')).toMatch(/controller is in HOLD/);
 expect(localizeMessage('en','모터 또는 피드백 오류: left: motor 2 fault 18. 오류를 해제한 뒤 복구하세요.')).toBe('Motor or feedback error: left: motor 2 fault 18. Clear the error before recovery.');
 expect(localizeMessage('en','제어기 상태 형식을 확인할 수 없습니다. 연결 상태를 확인하세요.')).toMatch(/unrecognized format/);
 expect(localizeMessage('en','이미 실행 준비 상태입니다. 현재 자세를 유지합니다.')).toMatch(/already ready/);
});
