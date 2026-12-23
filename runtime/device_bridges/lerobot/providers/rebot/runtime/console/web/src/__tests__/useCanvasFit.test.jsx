import {renderHook,act} from '@testing-library/react';
import {it,expect,vi,afterEach} from 'vitest';
import useCanvasFit from '../useCanvasFit';
afterEach(()=>{vi.useRealTimers();vi.unstubAllGlobals();});
it('refits after a visible canvas resize and suppresses a pending fit when hidden',()=>{
 vi.useFakeTimers();let resize;const disconnect=vi.fn();
 vi.stubGlobal('ResizeObserver',class{constructor(callback){resize=callback;}observe(){}disconnect(){disconnect();}});
 const fitView=vi.fn();const ref={current:document.createElement('section')};
 const {unmount}=renderHook(()=>useCanvasFit(ref,{fitView}));
 expect(resize).toBeTypeOf('function');
 act(()=>{resize([{contentRect:{width:900,height:440}}]);vi.advanceTimersByTime(100);});
 expect(fitView).toHaveBeenCalledOnce();
 act(()=>{resize([{contentRect:{width:600,height:440}}]);resize([{contentRect:{width:0,height:0}}]);vi.advanceTimersByTime(100);});
 expect(fitView).toHaveBeenCalledOnce();
 unmount();expect(disconnect).toHaveBeenCalledOnce();
});
