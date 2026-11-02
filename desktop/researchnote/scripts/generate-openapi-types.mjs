import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import openapiTS, { astToString, COMMENT_HEADER } from 'openapi-typescript';

const projectRoot = fileURLToPath(new URL('../', import.meta.url));
const schemaPath = new URL('openapi/researchapp-v2.json', new URL('../', import.meta.url));
const outputPath = new URL('src/lib/openapi/schema.generated.ts', new URL('../', import.meta.url));
const schema = JSON.parse(await readFile(schemaPath, 'utf8'));
const generated = `${COMMENT_HEADER}${astToString(await openapiTS(schema))}`;

await writeFile(outputPath, generated, 'utf8');
console.log(`${fileURLToPath(outputPath)} generated from ${projectRoot}openapi/researchapp-v2.json`);
