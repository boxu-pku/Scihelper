function getAttribute(source, name) {
  const match = String(source || '').match(new RegExp(`\\b${name}\\s*=\\s*(["'])([\\s\\S]*?)\\1`, 'i'));
  return match?.[2] || '';
}

export function parseBlockMarkdownMath(text = '') {
  const match = String(text).match(/^\s*\$\$\s*([\s\S]*?\S)\s*\$\$\s*$/);
  return match ? match[1].trim() : '';
}

export function findInlineMarkdownMath(text = '') {
  const source = String(text || '');
  const matches = [];
  const pattern = /(^|[^\\$])\$([^$\n]+?)\$(?!\$)/g;
  let match;
  while ((match = pattern.exec(source))) {
    const latex = match[2].trim();
    if (!latex || /^\d+(?:[.,]\d+)?$/.test(latex)) continue;
    const prefixLength = match[1].length;
    const from = match.index + prefixLength;
    matches.push({ from, to: from + latex.length + 2, latex });
  }
  return matches;
}

export function prepareTiptapMathHtml(html = '') {
  return String(html || '').replace(/<span\b([^>]*\bdata-formula\s*=\s*(["'])[\s\S]*?\2[^>]*)>[\s\S]*?<\/span>/gi, (full, attributes) => {
    const latex = getAttribute(attributes, 'data-formula');
    if (!latex) return full;
    const display = getAttribute(attributes, 'data-display');
    const isBlock = display === 'true' || display === 'block' || /\bblock-formula\b/i.test(attributes);
    return isBlock
      ? `<div data-type="block-math" data-latex="${latex}"></div>`
      : `<span data-type="inline-math" data-latex="${latex}"></span>`;
  });
}

export function editorMathHtmlToDelimitedText(html = '') {
  let source = prepareTiptapMathHtml(html);
  source = source.replace(/<div\b([^>]*\bdata-type\s*=\s*(["'])block-math\2[^>]*)>[\s\S]*?<\/div>/gi, (_full, attributes) => {
    const latex = getAttribute(attributes, 'data-latex');
    return latex ? ` $$${latex}$$ ` : ' ';
  });
  return source.replace(/<span\b([^>]*\bdata-type\s*=\s*(["'])inline-math\2[^>]*)>[\s\S]*?<\/span>/gi, (_full, attributes) => {
    const latex = getAttribute(attributes, 'data-latex');
    return latex ? ` $${latex}$ ` : ' ';
  });
}

export function renderMathHtmlForExport(html = '') {
  let source = prepareTiptapMathHtml(html);
  source = source.replace(/<div\b([^>]*\bdata-type\s*=\s*(["'])block-math\2[^>]*)>[\s\S]*?<\/div>/gi, (_full, attributes) => {
    const latex = getAttribute(attributes, 'data-latex');
    return `<div class="export-block-math"><code>$$${latex}$$</code></div>`;
  });
  return source.replace(/<span\b([^>]*\bdata-type\s*=\s*(["'])inline-math\2[^>]*)>[\s\S]*?<\/span>/gi, (_full, attributes) => {
    const latex = getAttribute(attributes, 'data-latex');
    return `<code class="export-inline-math">$${latex}$</code>`;
  });
}
