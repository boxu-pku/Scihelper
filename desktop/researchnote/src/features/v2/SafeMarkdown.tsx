import { useEffect, useId, useState } from 'react';
import type { ReactNode } from 'react';
import type { RootContent } from 'hast';
import { common, createLowlight } from 'lowlight';
import ReactMarkdown from 'react-markdown';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';

const SAFE_LINK_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);
const SAFE_IMAGE_PROTOCOLS = new Set(['http:', 'https:', 'blob:']);
const SAFE_RASTER_DATA_URL = /^data:image\/(?:png|jpe?g|gif|webp|avif);base64,[a-z0-9+/=\s]+$/i;
const MAX_HIGHLIGHT_CHARACTERS = 100_000;

const HIGHLIGHT_GRAMMARS = {
  bash: common.bash,
  c: common.c,
  cpp: common.cpp,
  csharp: common.csharp,
  css: common.css,
  diff: common.diff,
  go: common.go,
  java: common.java,
  javascript: common.javascript,
  json: common.json,
  markdown: common.markdown,
  python: common.python,
  r: common.r,
  rust: common.rust,
  sql: common.sql,
  typescript: common.typescript,
  xml: common.xml,
  yaml: common.yaml
} as const;

type HighlightLanguage = keyof typeof HIGHLIGHT_GRAMMARS;

const HIGHLIGHT_LANGUAGE_ALIASES: Readonly<Record<string, HighlightLanguage>> = {
  'c#': 'csharp',
  'c++': 'cpp',
  cs: 'csharp',
  htm: 'xml',
  html: 'xml',
  js: 'javascript',
  jsx: 'javascript',
  md: 'markdown',
  py: 'python',
  rs: 'rust',
  sh: 'bash',
  shell: 'bash',
  svg: 'xml',
  ts: 'typescript',
  tsx: 'typescript',
  yml: 'yaml',
  zsh: 'bash'
};

const syntaxHighlighter = createLowlight(HIGHLIGHT_GRAMMARS);

function isRelativeUrl(value: string): boolean {
  return /^(?:[#/?]|\.\.?\/)/.test(value);
}

function protocolOf(value: string): string | undefined {
  const match = /^([a-z][a-z\d+.-]*:)/i.exec(value);
  return match?.[1].toLowerCase();
}

/**
 * Keep generated Markdown declarative. In particular, do not let AI or imported
 * sources introduce javascript:, file:, SVG data URLs, or raw HTML execution.
 */
export function safeMarkdownUrl(value: string, key: string): string | undefined {
  const url = value.trim();
  if (!url || /[\u0000-\u001f\u007f]/.test(url)) return undefined;
  if (isRelativeUrl(url)) return url;

  const protocol = protocolOf(url);
  if (key === 'src') {
    if (SAFE_RASTER_DATA_URL.test(url)) return url;
    return protocol && SAFE_IMAGE_PROTOCOLS.has(protocol) ? url : undefined;
  }
  return protocol && SAFE_LINK_PROTOCOLS.has(protocol) ? url : undefined;
}

export function safeImageSource(value: string): string | undefined {
  return safeMarkdownUrl(value, 'src');
}

function codeFenceLanguage(className?: string): string | undefined {
  const languageClass = className?.split(/\s+/).find((value) => (
    /^language-[a-z0-9_+#.-]+$/i.test(value)
  ));
  return languageClass?.slice('language-'.length).toLowerCase();
}

function supportedHighlightLanguage(value?: string): HighlightLanguage | undefined {
  if (!value) return undefined;
  if (Object.hasOwn(HIGHLIGHT_GRAMMARS, value)) return value as HighlightLanguage;
  return HIGHLIGHT_LANGUAGE_ALIASES[value];
}

function safeHighlightClasses(value: unknown): string | undefined {
  const candidates = Array.isArray(value) ? value : typeof value === 'string' ? [value] : [];
  const classes = candidates
    .map(String)
    .filter((candidate) => /^hljs-[a-z0-9_-]+$/i.test(candidate));
  return classes.length ? classes.join(' ') : undefined;
}

function highlightedNode(node: RootContent, key: string): ReactNode {
  if (node.type === 'text') return node.value;
  if (node.type !== 'element') return null;
  return (
    <span key={key} className={safeHighlightClasses(node.properties.className)}>
      {node.children.map((child, index) => highlightedNode(child, `${key}-${index}`))}
    </span>
  );
}

function highlightedCode(source: string, language: HighlightLanguage): ReactNode[] | undefined {
  if (source.length > MAX_HIGHLIGHT_CHARACTERS) return undefined;
  try {
    const tree = syntaxHighlighter.highlight(language, source);
    return tree.children.map((node, index) => highlightedNode(node, `token-${index}`));
  } catch {
    // Broken or unsupported grammar input must leave the original code intact.
    return undefined;
  }
}

export interface SafeMarkdownProps {
  children: string;
  math?: boolean;
}

function MermaidDiagram({ source }: { source: string }) {
  const reactId = useId();
  const [imageUrl, setImageUrl] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    let objectUrl = '';
    setImageUrl('');
    setError('');

    void import('mermaid')
      .then(async ({ default: mermaid }) => {
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: 'strict',
          suppressErrorRendering: true,
          theme: 'neutral'
        });
        const id = `researchapp-mermaid-${reactId.replace(/[^a-z0-9_-]/gi, '')}`;
        const rendered = await mermaid.render(id, source);
        if (!active) return;
        objectUrl = URL.createObjectURL(new Blob([rendered.svg], { type: 'image/svg+xml' }));
        setImageUrl(objectUrl);
      })
      .catch((renderError: unknown) => {
        if (active) setError(renderError instanceof Error ? renderError.message : 'Mermaid 图表无法渲染');
      });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [reactId, source]);

  if (error) {
    return <pre className="v2-mermaid-error" role="alert"><code>{source}</code><span>{error}</span></pre>;
  }
  if (!imageUrl) return <div className="v2-mermaid-loading" role="status">正在渲染 Mermaid 图表…</div>;
  return <img className="v2-mermaid-diagram" src={imageUrl} alt="Markdown 中的 Mermaid 图表" />;
}

export function SafeMarkdown({ children, math = true }: SafeMarkdownProps) {
  return (
    <ReactMarkdown
      skipHtml
      remarkPlugins={math ? [remarkGfm, remarkMath] : [remarkGfm]}
      rehypePlugins={math ? [rehypeKatex] : []}
      urlTransform={safeMarkdownUrl}
      components={{
        a: ({ children: linkChildren, href, node: _node, ...props }) => (
          <a {...props} href={href} rel="noopener noreferrer">
            {linkChildren}
          </a>
        ),
        img: ({ alt, node: _node, ...props }) => <img {...props} alt={alt ?? ''} loading="lazy" referrerPolicy="no-referrer" />,
        code: ({ children: codeChildren, className, node: _node, ...props }) => {
          const source = String(codeChildren).replace(/\n$/, '');
          const requestedLanguage = codeFenceLanguage(className);
          if (requestedLanguage === 'mermaid') {
            return <MermaidDiagram source={source} />;
          }
          const language = supportedHighlightLanguage(requestedLanguage);
          const highlighted = language ? highlightedCode(source, language) : undefined;
          return (
            <code
              {...props}
              className={[className, highlighted ? 'hljs' : ''].filter(Boolean).join(' ') || undefined}
              {...(highlighted ? { 'data-highlight-language': language } : {})}
            >
              {highlighted ?? codeChildren}
            </code>
          );
        }
      }}
    >
      {children}
    </ReactMarkdown>
  );
}
