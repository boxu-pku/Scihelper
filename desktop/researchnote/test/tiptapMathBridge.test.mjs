import assert from 'node:assert/strict';
import test from 'node:test';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { BlockMath, InlineMath } from '@tiptap/extension-mathematics';

import MarkdownMathBridge, { migrateMarkdownMath } from '../src/components/extensions/MarkdownMathBridge.js';

const ResearchInlineMath = InlineMath.extend({ addInputRules: () => [] });
const ResearchBlockMath = BlockMath.extend({ addInputRules: () => [] });

function createMathEditor(content) {
  return new Editor({
    extensions: [StarterKit, ResearchInlineMath, ResearchBlockMath, MarkdownMathBridge],
    content,
  });
}

test('Tiptap migration converts standard Markdown inline and block delimiters into official math nodes', () => {
  const editor = createMathEditor({
    type: 'doc',
    content: [
      { type: 'paragraph', content: [{ type: 'text', text: '能量 $E=mc^2$，价格 $100$' }] },
      { type: 'paragraph', content: [{ type: 'text', text: '$$\\sum_{i=1}^{n} x_i$$' }] },
      { type: 'codeBlock', content: [{ type: 'text', text: '$code_should_stay$' }] },
    ],
  });

  migrateMarkdownMath(editor);
  const json = editor.getJSON();

  assert.equal(json.content[0].content[0].text, '能量 ');
  assert.equal(json.content[0].content[1].type, 'inlineMath');
  assert.equal(json.content[0].content[1].attrs.latex, 'E=mc^2');
  assert.equal(json.content[0].content[2].text, '，价格 $100$');
  assert.equal(json.content[1].type, 'blockMath');
  assert.equal(json.content[1].attrs.latex, '\\sum_{i=1}^{n} x_i');
  assert.equal(json.content[2].content[0].text, '$code_should_stay$');
  editor.destroy();
});

test('official Tiptap math commands update and delete a migrated formula', () => {
  const editor = createMathEditor({
    type: 'doc',
    content: [{ type: 'paragraph', content: [{ type: 'text', text: '$x^2$' }] }],
  });
  migrateMarkdownMath(editor);

  editor.commands.updateInlineMath({ latex: 'x^3', pos: 1 });
  assert.equal(editor.getJSON().content[0].content[0].attrs.latex, 'x^3');
  editor.commands.deleteInlineMath({ pos: 1 });
  assert.equal(editor.getJSON().content[0].content, undefined);
  editor.destroy();
});
