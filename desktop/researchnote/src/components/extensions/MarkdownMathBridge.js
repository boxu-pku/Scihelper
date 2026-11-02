import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { findInlineMarkdownMath, parseBlockMarkdownMath } from '../../lib/editorMathModel.js';

const markdownMathBridgeKey = new PluginKey('markdownMathBridge');

function createMarkdownMathTransaction(state) {
  const inlineType = state.schema.nodes.inlineMath;
  const blockType = state.schema.nodes.blockMath;
  if (!inlineType || !blockType) return null;

  const replacements = [];
  state.doc.descendants((node, pos, parent, index) => {
    if (node.type.name === 'paragraph' && node.isTextblock) {
      const latex = parseBlockMarkdownMath(node.textContent);
      if (latex && parent?.canReplaceWith(index, index + 1, blockType)) {
        replacements.push({ kind: 'block', from: pos, to: pos + node.nodeSize, latex });
        return false;
      }
    }
    if (!node.isText || !node.text || ['codeBlock', 'code'].includes(parent?.type?.name)) return true;
    for (const match of findInlineMarkdownMath(node.text)) {
      replacements.push({ kind: 'inline', from: pos + match.from, to: pos + match.to, latex: match.latex });
    }
    return true;
  });

  if (!replacements.length) return null;
  const transaction = state.tr;
  for (const replacement of replacements.sort((a, b) => b.from - a.from)) {
    const type = replacement.kind === 'block' ? blockType : inlineType;
    transaction.replaceWith(replacement.from, replacement.to, type.create({ latex: replacement.latex }));
  }
  transaction.setMeta(markdownMathBridgeKey, true);
  return transaction;
}

export function migrateMarkdownMath(editor) {
  const transaction = createMarkdownMathTransaction(editor.state);
  if (transaction?.docChanged) editor.view.dispatch(transaction);
}

export const MarkdownMathBridge = Extension.create({
  name: 'markdownMathBridge',

  addProseMirrorPlugins() {
    return [
      new Plugin({
        key: markdownMathBridgeKey,
        appendTransaction(transactions, _oldState, newState) {
          if (!transactions.some((transaction) => transaction.docChanged) || transactions.some((transaction) => transaction.getMeta(markdownMathBridgeKey))) return null;
          return createMarkdownMathTransaction(newState);
        },
      }),
    ];
  },
});

export default MarkdownMathBridge;
