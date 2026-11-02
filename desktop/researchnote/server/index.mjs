import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { createHttpServer } from './http.mjs';
import { createStore } from './store.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const port = Number(process.env.RESEARCH_DIARY_PORT ?? 4173);
const dataDir = path.resolve(projectRoot, process.env.RESEARCH_DIARY_DATA_DIR ?? 'data');
const staticDir = path.join(projectRoot, 'dist');

const store = createStore({ dataDir });
const server = createHttpServer({ store, staticDir });

server.listen(port, '127.0.0.1', () => {
  console.log(`Research Diary API listening at http://127.0.0.1:${port}`);
  console.log(`Data directory: ${dataDir}`);
});

function shutdown() {
  server.close(() => {
    store.close();
    process.exit(0);
  });
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

