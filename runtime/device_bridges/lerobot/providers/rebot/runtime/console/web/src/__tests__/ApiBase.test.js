import {afterEach, expect, it, vi} from 'vitest';
afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });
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
