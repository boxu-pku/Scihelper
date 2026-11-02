import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { SafeMarkdown, safeImageSource, safeMarkdownUrl } from './SafeMarkdown';
import workbenchStyles from '../../workbench/workbench.css?raw';
import v2Styles from './v2.css?raw';

afterEach(cleanup);

function cssBlock(styles: string, selector: string): string {
  const start = styles.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`CSS selector not found: ${selector}`);
  const bodyStart = styles.indexOf('{', start) + 1;
  const bodyEnd = styles.indexOf('}', bodyStart);
  return styles.slice(bodyStart, bodyEnd);
}

function cssHexProperties(styles: string, selector: string): Record<string, string> {
  return Object.fromEntries(
    [...cssBlock(styles, selector).matchAll(/(--[\w-]+):\s*(#[0-9a-f]{6})\s*;/gi)]
      .map((match) => [match[1], match[2].toLowerCase()])
  );
}

function relativeLuminance(hex: string): number {
  const channels = hex.match(/[0-9a-f]{2}/gi)?.map((value) => Number.parseInt(value, 16) / 255) ?? [];
  const linear = channels.map((value) => (
    value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  ));
  return 0.2126 * (linear[0] ?? 0) + 0.7152 * (linear[1] ?? 0) + 0.0722 * (linear[2] ?? 0);
}

function contrastRatio(foreground: string, background: string): number {
  const foregroundLuminance = relativeLuminance(foreground);
  const backgroundLuminance = relativeLuminance(background);
  return (Math.max(foregroundLuminance, backgroundLuminance) + 0.05)
    / (Math.min(foregroundLuminance, backgroundLuminance) + 0.05);
}

describe('SafeMarkdown', () => {
  it('rejects executable links, unsafe images, SVG data and raw HTML', () => {
    const { container } = render(
      <SafeMarkdown>{`<script>alert(1)</script>\n[bad](javascript:alert(1))\n![bad](data:image/svg+xml;base64,PHN2Zz4=)`}</SafeMarkdown>
    );

    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('a')?.getAttribute('href')).toBeNull();
    expect(container.querySelector('img')?.getAttribute('src')).toBeNull();
    expect(safeMarkdownUrl('file:///etc/passwd', 'href')).toBeUndefined();
    expect(safeImageSource('data:image/svg+xml;base64,PHN2Zz4=')).toBeUndefined();
  });

  it('keeps local content URLs, HTTPS references and raster data images', () => {
    expect(safeMarkdownUrl('/api/v1/files/hash', 'src')).toBe('/api/v1/files/hash');
    expect(safeMarkdownUrl('https://example.org/paper', 'href')).toBe('https://example.org/paper');
    expect(safeImageSource('data:image/png;base64,AAAA')).toBe('data:image/png;base64,AAAA');
  });

  it('highlights only approved fenced-code languages without creating executable HTML', () => {
    const malicious = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const { container } = render(
      <SafeMarkdown>{`\`\`\`javascript\nconst evidence = true;\n// ${malicious}\n\`\`\``}</SafeMarkdown>
    );

    const code = container.querySelector('code');
    expect(code?.classList.contains('hljs')).toBe(true);
    expect(code?.getAttribute('data-highlight-language')).toBe('javascript');
    expect(code?.querySelector('.hljs-keyword')?.textContent).toBe('const');
    expect(code?.textContent).toContain(malicious);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
  });

  it('normalizes approved aliases and safely falls back for unknown languages', () => {
    const { container, rerender } = render(
      <SafeMarkdown>{`\`\`\`py\nvalue = True\n\`\`\``}</SafeMarkdown>
    );

    expect(container.querySelector('code')?.getAttribute('data-highlight-language')).toBe('python');
    expect(container.querySelector('code')?.classList.contains('hljs')).toBe(true);

    rerender(<SafeMarkdown>{`\`\`\`untrusted-template\n{{ constructor.constructor("alert(1)")() }}\n\`\`\``}</SafeMarkdown>);
    const fallback = container.querySelector('code');
    expect(fallback?.classList.contains('hljs')).toBe(false);
    expect(fallback?.hasAttribute('data-highlight-language')).toBe(false);
    expect(fallback?.textContent?.trim()).toBe('{{ constructor.constructor("alert(1)")() }}');
    expect(fallback?.querySelector('span')).toBeNull();
  });

  it('keeps every syntax token readable on laboratory-light and dark-workbench code surfaces', () => {
    const lightWorkbench = cssHexProperties(workbenchStyles, '.ra-workbench');
    const darkWorkbench = cssHexProperties(
      workbenchStyles,
      '.ra-workbench[data-workbench-theme="dark"]'
    );
    const lightTokens = cssHexProperties(v2Styles, '.v2-surface');
    const darkTokens = cssHexProperties(
      v2Styles,
      '.ra-workbench[data-workbench-theme="dark"] .v2-surface'
    );
    const tokenNames = [
      '--v2-code-comment',
      '--v2-code-keyword',
      '--v2-code-string',
      '--v2-code-number',
      '--v2-code-title',
      '--v2-code-variable'
    ];

    for (const tokenName of tokenNames) {
      expect(contrastRatio(lightTokens[tokenName], lightWorkbench['--wb-code-bg'])).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(darkTokens[tokenName], darkWorkbench['--wb-code-bg'])).toBeGreaterThanOrEqual(4.5);
    }
  });
});
