import assert from 'node:assert/strict';
import test from 'node:test';

import {
  isMarkdownDocument,
  extractMarkdownSource,
  serializeMarkdownDocument,
  renderEditorDocument,
  MARKDOWN_DOCUMENT_PREFIX,
  stripHtml,
} from '../src/lib/keyDiaryModel.js';
import {
  editorMathHtmlToDelimitedText,
  findInlineMarkdownMath,
  parseBlockMarkdownMath,
  prepareTiptapMathHtml,
  renderMathHtmlForExport,
} from '../src/lib/editorMathModel.js';

test('isMarkdownDocument 识别 markdown 前缀内容', () => {
  assert.equal(isMarkdownDocument(''), false);
  assert.equal(isMarkdownDocument('<p>hello</p>'), false);
  assert.equal(isMarkdownDocument(MARKDOWN_DOCUMENT_PREFIX), true);
  assert.equal(isMarkdownDocument(`${MARKDOWN_DOCUMENT_PREFIX}# 标题`), true);
});

test('extractMarkdownSource 提取 markdown 源码', () => {
  assert.equal(extractMarkdownSource('<p>hello</p>'), '');
  assert.equal(extractMarkdownSource(`${MARKDOWN_DOCUMENT_PREFIX}# 标题`), '# 标题');
  assert.equal(extractMarkdownSource(`${MARKDOWN_DOCUMENT_PREFIX}第一行`), '第一行');
});

test('serializeMarkdownDocument 封装 markdown 内容（已废弃但保留兼容）', () => {
  const result = serializeMarkdownDocument('# 测试');
  assert.ok(result.startsWith(MARKDOWN_DOCUMENT_PREFIX));
  assert.ok(result.includes('# 测试'));
});

test('renderEditorDocument 将旧 markdown 前缀内容通过 marked 转为 HTML', () => {
  const markdown = '# 实验标题\n\n一段 **文字**。\n\n| a | b |\n|---|---|\n| 1 | 2 |';
  const stored = serializeMarkdownDocument(markdown);
  const html = renderEditorDocument(stored);

  assert.match(html, /<h1[^>]*>实验标题<\/h1>/);
  assert.match(html, /<strong>文字<\/strong>/);
  assert.match(html, /<table/);
  assert.match(html, /<td>1<\/td>/);
  assert.match(html, /<td>2<\/td>/);
});

test('renderEditorDocument 对纯 HTML 内容直通不处理', () => {
  const stored = '<p>普通 <strong>HTML</strong> 内容</p>';
  const html = renderEditorDocument(stored);
  assert.equal(html, stored);
});

test('renderEditorDocument 支持 GFM 和 breaks 选项', () => {
  const markdown = '第一行\n第二行\n\n- [x] 完成\n- [ ] 待办';
  const stored = serializeMarkdownDocument(markdown);
  const html = renderEditorDocument(stored);

  // breaks: true means single newlines become <br>
  assert.match(html, /<br/);
  // GFM task list
  assert.match(html, /<input[^>]*checked/);
});

test('stripHtml 处理 markdown 前缀和纯 HTML 内容', () => {
  // 纯 HTML
  const stripped = stripHtml('<p>Hello <strong>World</strong></p>');
  assert.equal(stripped, 'Hello World');

  // markdown 前缀内容
  const stored = serializeMarkdownDocument('# 标题\n\n一段文字。');
  const result = stripHtml(stored);
  assert.match(result, /标题/);
  assert.match(result, /一段文字/);
  // 不应包含 HTML 标签或 markdown 前缀
  assert.doesNotMatch(result, /keyandiary-markdown/);
  assert.doesNotMatch(result, /<h1/);
});

test('renderEditorDocument 处理空值', () => {
  assert.equal(renderEditorDocument(''), '');
  assert.equal(renderEditorDocument(null), '');
  assert.equal(renderEditorDocument(undefined), '');
});

test('Markdown 风格公式识别区分行内、块级、货币和转义美元符号', () => {
  assert.deepEqual(findInlineMarkdownMath('能量 $E=mc^2$，价格 $100$，保留 \\$text$'), [
    { from: 3, to: 11, latex: 'E=mc^2' },
  ]);
  assert.equal(parseBlockMarkdownMath('$$\n\\int_0^1 x\\,dx\n$$'), '\\int_0^1 x\\,dx');
  assert.equal(parseBlockMarkdownMath('正文 $$x^2$$ 后续'), '');
});

test('旧公式 HTML 迁移为 Tiptap 官方数学节点并可恢复 Markdown 文本', () => {
  const legacy = '<p>能量 <span class="math-formula inline-formula" data-formula="E=mc^2" data-display="false">$E=mc^2$</span></p>'
    + '<span class="math-formula block-formula" data-formula="\\int_0^1 x dx" data-display="true">$$\\int_0^1 x dx$$</span>';
  const migrated = prepareTiptapMathHtml(legacy);

  assert.match(migrated, /data-type="inline-math" data-latex="E=mc\^2"/);
  assert.match(migrated, /data-type="block-math" data-latex="\\int_0\^1 x dx"/);
  assert.match(editorMathHtmlToDelimitedText(migrated), /\$E=mc\^2\$/);
  assert.match(editorMathHtmlToDelimitedText(migrated), /\$\$\\int_0\^1 x dx\$\$/);
});

test('搜索文本与报告导出保留 Tiptap 数学节点中的 LaTeX', () => {
  const html = '<p>结果 <span data-type="inline-math" data-latex="E=mc^2"></span></p>'
    + '<div data-type="block-math" data-latex="\\sum_i x_i"></div>';

  assert.match(stripHtml(html), /\$E=mc\^2\$/);
  assert.match(stripHtml(html), /\$\$\\sum_i x_i\$\$/);
  assert.match(renderMathHtmlForExport(html), /export-inline-math/);
  assert.match(renderMathHtmlForExport(html), /export-block-math/);
});
