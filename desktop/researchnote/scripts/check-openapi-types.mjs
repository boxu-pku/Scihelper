import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import process from 'node:process';
import openapiTS, { astToString, COMMENT_HEADER } from 'openapi-typescript';

const projectRoot = resolve(import.meta.dirname, '..');
const python = existsSync(join(projectRoot, '.venv/bin/python'))
  ? join(projectRoot, '.venv/bin/python')
  : process.env.PYTHON || 'python3';
const temporaryRoot = mkdtempSync(join(tmpdir(), 'researchapp-openapi-check-'));

try {
  const schemaPath = join(temporaryRoot, 'researchapp-v2.json');
  const exportResult = spawnSync(
    python,
    ['scripts/export_openapi.py', '--output', schemaPath],
    { cwd: projectRoot, encoding: 'utf8' },
  );
  if (exportResult.status !== 0) {
    process.stderr.write(exportResult.stderr || exportResult.stdout);
    process.exit(exportResult.status || 1);
  }

  const schema = JSON.parse(readFileSync(schemaPath, 'utf8'));
  const expected = `${COMMENT_HEADER}${astToString(await openapiTS(schema))}`;
  const generatedPath = join(projectRoot, 'src/lib/openapi/schema.generated.ts');
  const actual = readFileSync(generatedPath, 'utf8');
  if (actual !== expected) {
    console.error(
      'Generated OpenAPI types are stale. Run `npm run api:generate` and review the contract diff.',
    );
    process.exit(1);
  }
  console.log('Generated OpenAPI types match the isolated FastAPI contract.');
} finally {
  rmSync(temporaryRoot, { recursive: true, force: true });
}
