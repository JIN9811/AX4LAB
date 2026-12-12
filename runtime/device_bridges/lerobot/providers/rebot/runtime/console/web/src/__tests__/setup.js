import '@testing-library/jest-dom/vitest';
import {cleanup} from '@testing-library/react';
import {afterEach} from 'vitest';
// JSDOM has no layout or DOMMatrix. ReactFlow reads the viewport zoom while
// refreshing handles; real handle geometry is checked in the browser QA flow.
globalThis.DOMMatrixReadOnly=class {constructor(){this.m22=1;}};
afterEach(cleanup);
