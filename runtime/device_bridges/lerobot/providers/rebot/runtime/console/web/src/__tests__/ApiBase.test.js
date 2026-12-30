import {afterEach, expect, it, vi} from 'vitest';
afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });
it('resets only the selected scene through the managed bridge',async()=>{
  vi.stubGlobal('__REBOT_CONSOLE__',{apiBase:'/api/manipulation',managedSession:true});
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({cleared:true,motion_executed:false})});
  vi.stubGlobal('fetch',fetch);
  const {api}=await import('../api.js');
  await api.resetSpecimen('isaac');
  expect(fetch).toHaveBeenCalledExactlyOnceWith('/api/manipulation/grasp/specimen/reset',
    expect.objectContaining({method:'POST',body:'{}',headers:expect.objectContaining({'X-AX4LAB-Target':'isaac'})}));
});
it('uses the declared managed endpoint without requesting a second session', async () => {
  vi.stubGlobal('__REBOT_CONSOLE__', {apiBase:'/api/manipulation',managedSession:true});
  const fetch = vi.fn().mockResolvedValue({ok:true,json:async()=>({id:'same-run'})}); vi.stubGlobal('fetch',fetch);
  const {api} = await import('../api.js');
  await api.start('existing',7,'planning','isaac');
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toBe('/api/manipulation/runs');
  expect(fetch.mock.calls[0][1].headers['X-AX4LAB-Target']).toBe('isaac');
});
it('retains standalone console session and API paths', async () => {
  vi.stubGlobal('__REBOT_CONSOLE__', undefined);
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({token:'existing-token'})});vi.stubGlobal('fetch',fetch);
  const {api}=await import('../api.js');await api.start('existing',7,'planning','physical');
  expect(fetch.mock.calls.map(call=>call[0])).toEqual(['/api/session','/api/runs']);
});
