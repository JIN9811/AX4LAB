import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({
  base: './',
  plugins: [react()],
  build: {rolldownOptions: {
    input: {index:'index.html','physical-skills':'src/bridgeSkills.jsx'},
    output: {entryFileNames: chunk=>chunk.name==='physical-skills'?'physical-skills.js':'assets/[name]-[hash].js'},
    preserveEntrySignatures:'strict',
  }},
  server: {proxy: {'/api': 'http://127.0.0.1:8787'}},
  test: {environment: 'jsdom', setupFiles: './src/__tests__/setup.js', css: false},
});
