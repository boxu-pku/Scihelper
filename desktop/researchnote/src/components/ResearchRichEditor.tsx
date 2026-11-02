// @ts-nocheck
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { EditorContent, useEditor } from '@tiptap/react';
import { BubbleMenu } from '@tiptap/react/menus';
import StarterKit from '@tiptap/starter-kit';
import Placeholder from '@tiptap/extension-placeholder';
import Image from '@tiptap/extension-image';
import { InlineMath, BlockMath } from '@tiptap/extension-mathematics';
import { Table } from '@tiptap/extension-table';
import TableRow from '@tiptap/extension-table-row';
import TableHeader from '@tiptap/extension-table-header';
import TableCell from '@tiptap/extension-table-cell';
import Link from '@tiptap/extension-link';
import Underline from '@tiptap/extension-underline';
import Subscript from '@tiptap/extension-subscript';
import Superscript from '@tiptap/extension-superscript';
import TextAlign from '@tiptap/extension-text-align';
import { TextStyle } from '@tiptap/extension-text-style';
import Color from '@tiptap/extension-color';
import Highlight from '@tiptap/extension-highlight';
import CodeBlockLowlight from '@tiptap/extension-code-block-lowlight';
import { common, createLowlight } from 'lowlight';
import { NodeSelection } from '@tiptap/pm/state';
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  Bold,
  Check,
  Code,
  Download,
  Expand,
  Heading1,
  Heading2,
  Heading3,
  Highlighter,
  ImagePlus,
  Italic,
  Link as LinkIcon,
  List,
  ListOrdered,
  Minus,
  Palette,
  Pilcrow,
  Plus,
  Quote,
  Redo2,
  RemoveFormatting,
  Save,
  Sigma,
  Strikethrough,
  Subscript as SubscriptIcon,
  Superscript as SuperscriptIcon,
  Trash2,
  Underline as UnderlineIcon,
  Undo2,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import katex from 'katex';
import { buildAnnotatedImageDataUrl, calculateInsertedImageSize, renderEditorDocument } from '../lib/keyDiaryModel.js';
import { prepareTiptapMathHtml } from '../lib/editorMathModel.js';
import MarkdownMathBridge, { migrateMarkdownMath } from './extensions/MarkdownMathBridge.js';
import 'katex/dist/katex.min.css';

const lowlight = createLowlight(common);
const ResearchInlineMath = InlineMath.extend({ addInputRules: () => [] });
const ResearchBlockMath = BlockMath.extend({ addInputRules: () => [] });

const FORMULA_TEMPLATES = [
  { label: '分式', value: '\\frac{a}{b}' },
  { label: '根式', value: '\\sqrt{x}' },
  { label: '积分', value: '\\int_{a}^{b} f(x)\\,dx' },
  { label: '求和', value: '\\sum_{i=1}^{n} x_i' },
  { label: '极限', value: '\\lim_{x \\to 0} f(x)' },
  { label: '矩阵', value: '\\begin{bmatrix} a & b \\\\ c & d \\end{bmatrix}' },
  { label: '希腊字母', value: '\\alpha + \\beta = \\gamma' },
  { label: '化学箭头', value: 'A \\xrightarrow{k} B' },
];

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(reader.error || new Error('图片读取失败'));
    reader.readAsDataURL(file);
  });
}

function readImageSize(source) {
  return new Promise((resolve) => {
    const image = new window.Image();
    image.onload = () => resolve({ width: image.naturalWidth, height: image.naturalHeight });
    image.onerror = () => resolve({ width: 640, height: 480 });
    image.src = source;
  });
}

async function downloadImageSource(source, filename = 'research-image.png') {
  const response = await fetch(source);
  if (!response.ok) throw new Error('图片读取失败');
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

function imageDownloadName(image, fallback = 'research-image') {
  const raw = String(image?.title || image?.alt || fallback).replace(/[\\/:*?"<>|]+/g, '-').trim() || fallback;
  const mime = String(image?.src || '').match(/^data:image\/([a-zA-Z0-9+.-]+);/)?.[1]?.toLowerCase();
  const extension = mime === 'svg+xml' ? 'svg' : mime === 'jpeg' ? 'jpg' : mime || 'png';
  return `${raw}.${extension}`;
}

function ToolButton({ label, children, onClick, disabled = false, danger = false, active = false }) {
  return (
    <button
      type="button"
      className={`editor-tool-button ${danger ? 'danger' : ''} ${active ? 'active' : ''}`}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

function CommandButton({ label, icon, onClick, active = false }) {
  return (
    <button
      type="button"
      className={`editor-command-button ${active ? 'active' : ''}`}
      aria-label={label}
      title={label}
      onClick={onClick}
    >
      {icon}
      <span>{label}</span>
    </button>
  );
}

function FormulaEditorDialog({ formula, onCommit, onDelete, onClose }) {
  const [latex, setLatex] = useState(formula.latex || (formula.display ? '\\int_0^\\infty e^{-x^2} dx' : 'E = mc^2'));
  const textareaRef = useRef(null);
  const display = Boolean(formula.display);
  const preview = useMemo(() => {
    try {
      return katex.renderToString(latex || '\\text{输入 LaTeX 公式}', {
        throwOnError: false,
        strict: false,
        trust: false,
        displayMode: display,
      });
    } catch {
      return '<span class="formula-preview-error">暂时无法渲染，请检查 LaTeX 语法</span>';
    }
  }, [latex, display]);

  useEffect(() => {
    textareaRef.current?.focus();
    textareaRef.current?.select();
  }, []);

  const commit = () => {
    const value = latex.trim();
    if (value) onCommit(value);
  };

  const handleKeyDown = (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      event.preventDefault();
      commit();
    } else if (!display && event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      commit();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
    }
  };

  return createPortal(
    <div className="formula-workspace-backdrop" onMouseDown={onClose}>
      <section className="formula-workspace" role="dialog" aria-modal="true" aria-label={formula.mode === 'edit' ? '编辑公式' : '插入公式'} onMouseDown={(event) => event.stopPropagation()}>
        <header className="formula-workspace-header">
          <div>
            <span>{display ? '块级公式' : '行内公式'}</span>
            <h3>{formula.mode === 'edit' ? '编辑公式' : '插入公式'}</h3>
          </div>
          <button type="button" onClick={onClose} aria-label="关闭公式编辑器"><X size={18} /></button>
        </header>
        <div className="formula-workspace-body">
          <div className="formula-source-pane">
            <label htmlFor="formula-latex-source">LaTeX 源码</label>
            <textarea
              id="formula-latex-source"
              ref={textareaRef}
              value={latex}
              onChange={(event) => setLatex(event.target.value)}
              onKeyDown={handleKeyDown}
              rows={display ? 8 : 5}
              spellCheck={false}
            />
            <div className="formula-template-grid">
              {FORMULA_TEMPLATES.map((template) => (
                <button type="button" key={template.label} onClick={() => setLatex(template.value)}>{template.label}</button>
              ))}
            </div>
            <p className="formula-markdown-hint">
              正文中直接输入 <code>$E=mc^2$</code> 或独立一段 <code>$$...$$</code>，闭合后会自动转换为公式。
            </p>
          </div>
          <div className="formula-preview-pane">
            <span>实时预览</span>
            <div className="formula-live-preview" dangerouslySetInnerHTML={{ __html: preview }} />
            <code className="formula-delimiter-preview">{display ? `$$\n${latex}\n$$` : `$${latex}$`}</code>
          </div>
        </div>
        <footer className="formula-workspace-actions">
          {formula.mode === 'edit' && <button type="button" className="btn-ghost danger" onClick={onDelete}><Trash2 size={15} />删除公式</button>}
          <span />
          <button type="button" className="btn-ghost" onClick={onClose}>取消</button>
          <button type="button" className="btn-primary" disabled={!latex.trim()} onClick={commit}>应用公式</button>
        </footer>
      </section>
    </div>,
    document.body
  );
}

function ImageInspector({ image, onClose, onResize, onAnnotate, onPreview, onReplace, onDelete }) {
  if (!image) return null;
  return (
    <div className="editor-image-tools edit-only">
      <div className="editor-image-summary">
        <strong>{image.alt || '科研图片'}</strong>
        <span>拖动图片边缘或滑块调整大小</span>
      </div>
      <ToolButton label="缩小图片" onClick={() => onResize(image.width - 80)}><Minus size={16} /></ToolButton>
      <input aria-label="图片宽度" type="range" min="120" max="1600" step="10" value={Math.round(image.width)} onChange={(event) => onResize(Number(event.target.value))} />
      <strong className="editor-image-width">{Math.round(image.width)} px</strong>
      <ToolButton label="放大图片" onClick={() => onResize(image.width + 80)}><Plus size={16} /></ToolButton>
      <button type="button" className="editor-image-command" onClick={onPreview}>预览</button>
      <button type="button" className="editor-image-command" onClick={onReplace}>替换</button>
      <button type="button" className="editor-image-command" onClick={onAnnotate}>标注</button>
      <ToolButton label="删除图片" danger onClick={onDelete}><Trash2 size={16} /></ToolButton>
      <ToolButton label="关闭图片工具" onClick={onClose}><X size={16} /></ToolButton>
    </div>
  );
}

function selectedImageState(editor) {
  const { selection } = editor.state;
  const node = selection.node;
  if (!node || node.type.name !== 'image') return null;
  return {
    ...node.attrs,
    pos: selection.from,
    width: Number(node.attrs.width) || 640,
    height: Number(node.attrs.height) || 0,
  };
}

function updateImageNodeAtPosition(editor, pos, attrs) {
  const node = editor?.state?.doc?.nodeAt(pos);
  if (!node || node.type.name !== 'image') return false;
  const transaction = editor.state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, ...attrs });
  editor.view.dispatch(transaction);
  return true;
}

export default function ResearchRichEditor({ html = '', placeholder = '开始撰写…', onSave, title = '科研记录' }) {
  const fileInputRef = useRef(null);
  const replaceImageRef = useRef(null);
  const saveTimerRef = useRef(null);
  const onSaveRef = useRef(onSave);
  const lastSavedRef = useRef(String(html || ''));
  const initialContentRef = useRef(prepareTiptapMathHtml(renderEditorDocument(html)));
  const formulaEditorRef = useRef(null);
  const [saveState, setSaveState] = useState('saved');
  const [expanded, setExpanded] = useState(false);
  const [selectedImage, setSelectedImage] = useState(null);
  const [previewImage, setPreviewImage] = useState(null);
  const [annotationEditor, setAnnotationEditor] = useState(null);
  const [imageUrlDialog, setImageUrlDialog] = useState(null);
  const [formulaDialog, setFormulaDialog] = useState(null);
  const [charCount, setCharCount] = useState(0);
  const [imageDragActive, setImageDragActive] = useState(false);
  const [imageDropError, setImageDropError] = useState('');
  const [imageToolError, setImageToolError] = useState('');

  useEffect(() => {
    onSaveRef.current = onSave;
  }, [onSave]);

  formulaEditorRef.current = (node, pos, display) => {
    setFormulaDialog({ mode: 'edit', display, latex: node.attrs.latex || '', pos, nodeSize: node.nodeSize });
  };

  const editor = useEditor({
    extensions: [
      StarterKit.configure({ codeBlock: false, link: false, underline: false, history: { depth: 100 } }),
      Placeholder.configure({ placeholder }),
      Image.configure({
        allowBase64: true,
        HTMLAttributes: { class: 'research-editor-image', loading: 'lazy' },
        resize: {
          enabled: true,
          directions: ['left', 'right', 'bottom-left', 'bottom-right'],
          minWidth: 120,
          minHeight: 80,
          alwaysPreserveAspectRatio: true,
        },
      }),
      Table.configure({ resizable: true }),
      TableRow,
      TableHeader,
      TableCell,
      Link.configure({ openOnClick: false, HTMLAttributes: { rel: 'noopener noreferrer' } }),
      Underline,
      Subscript,
      Superscript,
      TextStyle,
      Color.configure({ types: ['textStyle'] }),
      Highlight.configure({ multicolor: true }),
      TextAlign.configure({ types: ['heading', 'paragraph'], defaultAlignment: 'left' }),
      CodeBlockLowlight.configure({ lowlight }),
      ResearchInlineMath.configure({
        onClick: (node, pos) => formulaEditorRef.current?.(node, pos, false),
        katexOptions: { throwOnError: false, strict: false, trust: false },
      }),
      ResearchBlockMath.configure({
        onClick: (node, pos) => formulaEditorRef.current?.(node, pos, true),
        katexOptions: { throwOnError: false, strict: false, trust: false, displayMode: true },
      }),
      MarkdownMathBridge,
    ],
    content: initialContentRef.current || '',
    autofocus: false,
    editable: true,
    editorProps: {
      attributes: { 'aria-label': `${title}正文编辑器` },
      handleClickOn(view, _pos, node, nodePos) {
        if (node.type.name !== 'image') return false;
        view.dispatch(view.state.tr.setSelection(NodeSelection.create(view.state.doc, nodePos)));
        return true;
      },
    },
    onCreate: ({ editor: currentEditor }) => {
      migrateMarkdownMath(currentEditor);
      setCharCount(currentEditor.getText().length);
    },
    onSelectionUpdate: ({ editor: currentEditor }) => {
      setSelectedImage(selectedImageState(currentEditor));
    },
    onUpdate: ({ editor: currentEditor }) => {
      if (currentEditor.getText().includes('$')) migrateMarkdownMath(currentEditor);
      setCharCount(currentEditor.getText().length);
      setSelectedImage(selectedImageState(currentEditor));
      setSaveState('dirty');
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = window.setTimeout(() => {
        const nextHtml = currentEditor.getHTML();
        lastSavedRef.current = nextHtml;
        onSaveRef.current(nextHtml);
        setSaveState('saved');
      }, 700);
    },
  });

  const saveNow = useCallback(() => {
    if (!editor) return;
    window.clearTimeout(saveTimerRef.current);
    const nextHtml = editor.getHTML();
    if (nextHtml !== lastSavedRef.current) {
      lastSavedRef.current = nextHtml;
      onSaveRef.current(nextHtml);
    }
    setSaveState('saved');
  }, [editor]);

  useEffect(() => {
    if (!editor) return;
    const incoming = String(html || '');
    if (incoming === lastSavedRef.current) return;
    lastSavedRef.current = incoming;
    editor.commands.setContent(prepareTiptapMathHtml(renderEditorDocument(incoming)), { emitUpdate: false });
    migrateMarkdownMath(editor);
    setSelectedImage(null);
  }, [html, editor]);

  useEffect(() => () => window.clearTimeout(saveTimerRef.current), []);

  useEffect(() => {
    document.body.classList.toggle('editor-focus-open', expanded);
    const handleKeyDown = (event) => {
      if (expanded && event.key === 'Escape' && !formulaDialog && !annotationEditor) setExpanded(false);
      if (expanded && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        saveNow();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.classList.remove('editor-focus-open');
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [expanded, formulaDialog, annotationEditor, saveNow]);

  useEffect(() => {
    if (!formulaDialog && !annotationEditor && !previewImage && !imageUrlDialog) return undefined;
    document.body.classList.add('editor-modal-open');
    return () => document.body.classList.remove('editor-modal-open');
  }, [formulaDialog, annotationEditor, previewImage, imageUrlDialog]);

  useEffect(() => {
    if (!editor) return undefined;
    const handleBlur = () => saveNow();
    editor.on('blur', handleBlur);
    return () => editor.off('blur', handleBlur);
  }, [editor, saveNow]);

  const openInsertFormula = (display) => {
    if (!editor) return;
    const { from, to } = editor.state.selection;
    const selectedText = from === to ? '' : editor.state.doc.textBetween(from, to, ' ').trim();
    setFormulaDialog({ mode: 'insert', display, latex: selectedText });
  };

  const commitFormula = (latex) => {
    if (!editor || !formulaDialog) return;
    if (formulaDialog.mode === 'edit') {
      const command = formulaDialog.display ? 'updateBlockMath' : 'updateInlineMath';
      editor.commands[command]({ latex, pos: formulaDialog.pos });
    } else if (formulaDialog.display) {
      editor.chain().focus().insertBlockMath({ latex }).run();
    } else {
      editor.chain().focus().insertInlineMath({ latex }).run();
    }
    setFormulaDialog(null);
  };

  const deleteFormula = () => {
    if (!editor || formulaDialog?.mode !== 'edit') return;
    const command = formulaDialog.display ? 'deleteBlockMath' : 'deleteInlineMath';
    editor.commands[command]({ pos: formulaDialog.pos });
    setFormulaDialog(null);
  };

  const handleImageUpload = async (file) => {
    if (!editor || !file) return;
    const url = await readFileAsDataUrl(file);
    const naturalSize = await readImageSize(url);
    const replacement = replaceImageRef.current;
    if (replacement) {
      const replacementSize = calculateInsertedImageSize(naturalSize.width, naturalSize.height, {
        maxWidth: replacement.width || 640,
      });
      editor.chain().focus().setNodeSelection(replacement.pos).updateAttributes('image', {
        src: url,
        alt: file.name || replacement.alt || '科研图片',
        title: file.name || replacement.title || '科研图片',
        width: replacementSize.width,
        height: replacementSize.height,
      }).run();
      replaceImageRef.current = null;
      setSelectedImage(null);
      return;
    }
    const size = calculateInsertedImageSize(naturalSize.width, naturalSize.height);
    editor.chain().focus().setImage({
      src: url,
      alt: file.name || '科研图片',
      title: file.name || '科研图片',
      width: size.width,
      height: size.height,
    }).run();
  };

  const handleReplaceImage = () => {
    if (!selectedImage) return;
    replaceImageRef.current = selectedImage;
    fileInputRef.current?.click();
  };

  const handleImageDrop = async (event) => {
    event.preventDefault();
    setImageDragActive(false);
    const file = [...(event.dataTransfer?.files || [])].find((item) => item.type.startsWith('image/'));
    if (!file) {
      setImageDropError('请拖入 PNG、JPEG、WebP、GIF 或 SVG 图片');
      return;
    }
    setImageDropError('');
    if (selectedImage) replaceImageRef.current = selectedImage;
    await handleImageUpload(file);
  };

  const insertImageFromUrl = async () => {
    if (!editor || !imageUrlDialog?.url?.trim()) return;
    const url = imageUrlDialog.url.trim();
    setImageUrlDialog((current) => ({ ...current, busy: true, error: '' }));
    try {
      const naturalSize = await readImageSize(url);
      const size = calculateInsertedImageSize(naturalSize.width, naturalSize.height);
      editor.chain().focus().setImage({
        src: url,
        alt: imageUrlDialog.alt.trim() || '科研图片',
        title: imageUrlDialog.alt.trim() || '科研图片',
        width: size.width,
        height: size.height,
      }).run();
      setImageUrlDialog(null);
    } catch {
      setImageUrlDialog((current) => ({ ...current, busy: false, error: '无法加载该图片，请检查 URL 或跨域访问设置。' }));
    }
  };

  const handleResizeImage = (width) => {
    if (!editor || !selectedImage) return;
    const clampedWidth = Math.min(1600, Math.max(120, Number(width) || 640));
    const ratio = selectedImage.width > 0 && selectedImage.height > 0 ? selectedImage.height / selectedImage.width : 0;
    const attrs = { width: clampedWidth };
    if (ratio) attrs.height = Math.round(clampedWidth * ratio);
    editor.chain().focus().setNodeSelection(selectedImage.pos).updateAttributes('image', attrs).run();
    const nodeDom = editor.view.nodeDOM(selectedImage.pos);
    const imageElement = nodeDom?.matches?.('img') ? nodeDom : nodeDom?.querySelector?.('img');
    if (imageElement) {
      imageElement.style.width = `${attrs.width}px`;
      if (attrs.height) imageElement.style.height = `${attrs.height}px`;
    }
    setSelectedImage((current) => current ? { ...current, ...attrs } : null);
  };

  const handleDeleteImage = () => {
    if (!editor || !selectedImage) return;
    editor.chain().focus().setNodeSelection(selectedImage.pos).deleteSelection().run();
    setSelectedImage(null);
  };

  const handleAnnotateImage = async () => {
    if (!selectedImage) return;
    const naturalSize = await readImageSize(selectedImage.src);
    const canvasSize = calculateInsertedImageSize(naturalSize.width, naturalSize.height, { maxWidth: 960 });
    setAnnotationEditor({
      ...selectedImage,
      zoom: 1,
      text: '关键区域',
      color: '#ef4444',
      x: Math.round(canvasSize.width * 0.18),
      y: Math.round(canvasSize.height * 0.18),
      canvasWidth: canvasSize.width,
      canvasHeight: canvasSize.height,
    });
  };

  const saveAnnotation = () => {
    if (!annotationEditor || !editor) return;
    const source = buildAnnotatedImageDataUrl({
      source: annotationEditor.src,
      width: annotationEditor.canvasWidth,
      height: annotationEditor.canvasHeight,
      annotations: [{ text: annotationEditor.text, color: annotationEditor.color, x: annotationEditor.x, y: annotationEditor.y }],
    });
    const updated = updateImageNodeAtPosition(editor, annotationEditor.pos, {
      src: source,
      alt: `${annotationEditor.alt || '科研图片'}（已标注）`,
    });
    if (!updated) return;
    editor.commands.focus();
    setAnnotationEditor(null);
    setSelectedImage(null);
  };

  const saveImageFile = async (image) => {
    setImageToolError('');
    try {
      await downloadImageSource(image.src, imageDownloadName(image));
    } catch {
      setImageToolError('保存图片失败。远程图片可能禁止跨域下载，请先通过本地上传插入。');
    }
  };

  if (!editor) {
    return <div className="research-rich-editor"><div className="research-editor-status"><span>正在加载编辑器…</span></div></div>;
  }

  const editorSurface = (
    <div className="rich-editor-shell">
      <div className="research-editor-toolbar edit-only">
        <div className="editor-tool-group">
          <ToolButton label="撤销" onClick={() => editor.chain().focus().undo().run()} disabled={!editor.can().undo()}><Undo2 size={16} /></ToolButton>
          <ToolButton label="重做" onClick={() => editor.chain().focus().redo().run()} disabled={!editor.can().redo()}><Redo2 size={16} /></ToolButton>
        </div>
        <div className="editor-tool-group">
          <ToolButton label="加粗" active={editor.isActive('bold')} onClick={() => editor.chain().focus().toggleBold().run()}><Bold size={16} /></ToolButton>
          <ToolButton label="斜体" active={editor.isActive('italic')} onClick={() => editor.chain().focus().toggleItalic().run()}><Italic size={16} /></ToolButton>
          <ToolButton label="下划线" active={editor.isActive('underline')} onClick={() => editor.chain().focus().toggleUnderline().run()}><UnderlineIcon size={16} /></ToolButton>
          <ToolButton label="删除线" active={editor.isActive('strike')} onClick={() => editor.chain().focus().toggleStrike().run()}><Strikethrough size={16} /></ToolButton>
          <ToolButton label="行内代码" active={editor.isActive('code')} onClick={() => editor.chain().focus().toggleCode().run()}><Code size={16} /></ToolButton>
          <ToolButton label="清除格式" onClick={() => editor.chain().focus().clearNodes().unsetAllMarks().run()}><RemoveFormatting size={16} /></ToolButton>
        </div>
        <div className="editor-tool-group editor-color-tools">
          <span className="editor-color-control" title="文字颜色"><Palette size={14} /><input aria-label="文字颜色" type="color" value={editor.getAttributes('textStyle').color || '#111827'} onChange={(event) => editor.chain().focus().setColor(event.target.value).run()} /></span>
          <span className="editor-color-control" title="高亮背景"><Highlighter size={14} /><input aria-label="高亮颜色" type="color" value="#fef08a" onChange={(event) => editor.chain().focus().toggleHighlight({ color: event.target.value }).run()} /></span>
          <ToolButton label="取消高亮" onClick={() => editor.chain().focus().unsetHighlight().run()}><Highlighter size={14} /></ToolButton>
        </div>
        <div className="editor-tool-group">
          <ToolButton label="标题 1" active={editor.isActive('heading', { level: 1 })} onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}><Heading1 size={16} /></ToolButton>
          <ToolButton label="标题 2" active={editor.isActive('heading', { level: 2 })} onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}><Heading2 size={16} /></ToolButton>
          <ToolButton label="标题 3" active={editor.isActive('heading', { level: 3 })} onClick={() => editor.chain().focus().toggleHeading({ level: 3 }).run()}><Heading3 size={16} /></ToolButton>
          <ToolButton label="正文" active={editor.isActive('paragraph')} onClick={() => editor.chain().focus().setParagraph().run()}><Pilcrow size={16} /></ToolButton>
        </div>
        <div className="editor-tool-group">
          <ToolButton label="无序列表" active={editor.isActive('bulletList')} onClick={() => editor.chain().focus().toggleBulletList().run()}><List size={16} /></ToolButton>
          <ToolButton label="有序列表" active={editor.isActive('orderedList')} onClick={() => editor.chain().focus().toggleOrderedList().run()}><ListOrdered size={16} /></ToolButton>
          <ToolButton label="引用" active={editor.isActive('blockquote')} onClick={() => editor.chain().focus().toggleBlockquote().run()}><Quote size={16} /></ToolButton>
          <ToolButton label="代码块" active={editor.isActive('codeBlock')} onClick={() => editor.chain().focus().toggleCodeBlock().run()}><Code size={16} /></ToolButton>
          <ToolButton label="链接" onClick={() => { const url = window.prompt('输入链接 URL'); if (url) editor.chain().focus().setLink({ href: url }).run(); }}><LinkIcon size={16} /></ToolButton>
          <ToolButton label="下标" active={editor.isActive('subscript')} onClick={() => editor.chain().focus().toggleSubscript().run()}><SubscriptIcon size={16} /></ToolButton>
          <ToolButton label="上标" active={editor.isActive('superscript')} onClick={() => editor.chain().focus().toggleSuperscript().run()}><SuperscriptIcon size={16} /></ToolButton>
          <ToolButton label="左对齐" active={editor.isActive({ textAlign: 'left' })} onClick={() => editor.chain().focus().setTextAlign('left').run()}><AlignLeft size={15} /></ToolButton>
          <ToolButton label="居中" active={editor.isActive({ textAlign: 'center' })} onClick={() => editor.chain().focus().setTextAlign('center').run()}><AlignCenter size={15} /></ToolButton>
          <ToolButton label="右对齐" active={editor.isActive({ textAlign: 'right' })} onClick={() => editor.chain().focus().setTextAlign('right').run()}><AlignRight size={15} /></ToolButton>
        </div>
        <div className="editor-tool-actions">
          <CommandButton label="行内公式" icon={<Sigma size={16} />} onClick={() => openInsertFormula(false)} />
          <CommandButton label="块级公式" icon={<Sigma size={16} />} onClick={() => openInsertFormula(true)} />
          <ToolButton label="插入图片" onClick={() => fileInputRef.current?.click()}><ImagePlus size={17} /></ToolButton>
          <ToolButton label="通过链接插图" onClick={() => setImageUrlDialog({ url: '', alt: '', busy: false, error: '' })}><LinkIcon size={17} /></ToolButton>
          <ToolButton label="立即保存" onClick={saveNow}><Save size={17} /></ToolButton>
          <CommandButton label={expanded ? '退出专注' : '专注写作'} icon={expanded ? <X size={16} /> : <Expand size={16} />} onClick={() => expanded ? (saveNow(), setExpanded(false)) : setExpanded(true)} />
        </div>
        <input ref={fileInputRef} type="file" accept="image/*" hidden onChange={(event) => { handleImageUpload(event.target.files?.[0]); event.target.value = ''; }} />
      </div>

      <ImageInspector image={selectedImage} onClose={() => setSelectedImage(null)} onResize={handleResizeImage} onAnnotate={() => { setImageToolError(''); handleAnnotateImage(); }} onPreview={() => { setImageToolError(''); setPreviewImage({ ...selectedImage, zoom: 1 }); }} onReplace={handleReplaceImage} onDelete={handleDeleteImage} />

      <BubbleMenu editor={editor} className="research-editor-bubble" tippyOptions={{ duration: 140, placement: 'top' }}>
        <ToolButton label="加粗" active={editor.isActive('bold')} onClick={() => editor.chain().focus().toggleBold().run()}><Bold size={15} /></ToolButton>
        <ToolButton label="斜体" active={editor.isActive('italic')} onClick={() => editor.chain().focus().toggleItalic().run()}><Italic size={15} /></ToolButton>
        <ToolButton label="下划线" active={editor.isActive('underline')} onClick={() => editor.chain().focus().toggleUnderline().run()}><UnderlineIcon size={15} /></ToolButton>
        <ToolButton label="琥珀文字" onClick={() => editor.chain().focus().setColor('#b45309').run()}><span className="editor-bubble-swatch" style={{ background: '#b45309' }} /></ToolButton>
        <ToolButton label="海蓝文字" onClick={() => editor.chain().focus().setColor('#0369a1').run()}><span className="editor-bubble-swatch" style={{ background: '#0369a1' }} /></ToolButton>
        <ToolButton label="青绿文字" onClick={() => editor.chain().focus().setColor('#047857').run()}><span className="editor-bubble-swatch" style={{ background: '#047857' }} /></ToolButton>
        <ToolButton label="柔黄高亮" onClick={() => editor.chain().focus().toggleHighlight({ color: '#fef08a' }).run()}><span className="editor-bubble-swatch highlight" style={{ background: '#fef08a' }} /></ToolButton>
        <ToolButton label="浅蓝高亮" onClick={() => editor.chain().focus().toggleHighlight({ color: '#bae6fd' }).run()}><span className="editor-bubble-swatch highlight" style={{ background: '#bae6fd' }} /></ToolButton>
        <ToolButton label="浅绿高亮" onClick={() => editor.chain().focus().toggleHighlight({ color: '#bbf7d0' }).run()}><span className="editor-bubble-swatch highlight" style={{ background: '#bbf7d0' }} /></ToolButton>
        <ToolButton label="清除格式" onClick={() => editor.chain().focus().unsetAllMarks().run()}><RemoveFormatting size={15} /></ToolButton>
        <ToolButton label="插入图片" onClick={() => fileInputRef.current?.click()}><ImagePlus size={15} /></ToolButton>
        <ToolButton label="行内公式" onClick={() => openInsertFormula(false)}><Sigma size={15} /></ToolButton>
        <ToolButton label="链接" onClick={() => { const url = window.prompt('输入链接 URL'); if (url) editor.chain().focus().setLink({ href: url }).run(); }}><LinkIcon size={15} /></ToolButton>
      </BubbleMenu>

      <div
        className={`research-editor-canvas editor-image-dropzone ${imageDragActive ? 'is-dragging-image' : ''}`}
        onDragEnter={(event) => { if (event.dataTransfer?.types?.includes('Files')) { event.preventDefault(); setImageDragActive(true); } }}
        onDragOver={(event) => { if (event.dataTransfer?.types?.includes('Files')) { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; } }}
        onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setImageDragActive(false); }}
        onDrop={handleImageDrop}
      >
        {imageDragActive && <div className="editor-image-drop-overlay">{selectedImage ? '释放以替换所选图片' : '释放以插入图片'}</div>}
        <EditorContent editor={editor} />
      </div>
      {imageDropError && <div className="editor-drop-error" role="alert">{imageDropError}</div>}
      <div className="research-editor-status">
        <span>{saveState === 'saved' ? <Check size={13} /> : null}{saveState === 'saved' ? '已自动保存' : '正在编辑'}</span>
        <span className="editor-math-status"><Sigma size={12} />输入 $...$ / $$...$$ 自动渲染</span>
        <span>{charCount} 字符 · Tiptap + KaTeX</span>
      </div>
    </div>
  );

  return (
    <div className={`research-rich-editor ${expanded ? 'is-expanded' : ''}`}>
      {!expanded && editorSurface}
      {expanded && createPortal(
        <div className="editor-focus-overlay" role="dialog" aria-modal="true" aria-label={`${title}专注写作`}>
          <header className="editor-focus-header">
            <div><span>Focus Writing</span><strong>{title}</strong></div>
            <button type="button" onClick={() => { saveNow(); setExpanded(false); }} aria-label="关闭专注写作"><X size={20} /></button>
          </header>
          <main className="editor-focus-main">{editorSurface}</main>
        </div>,
        document.body
      )}
      {formulaDialog && <FormulaEditorDialog formula={formulaDialog} onCommit={commitFormula} onDelete={deleteFormula} onClose={() => setFormulaDialog(null)} />}
      {imageUrlDialog && createPortal(
        <div className="image-preview-overlay" onMouseDown={() => !imageUrlDialog.busy && setImageUrlDialog(null)} role="dialog" aria-modal="true" aria-label="通过链接插入图片">
          <section className="image-url-dialog" onMouseDown={(event) => event.stopPropagation()}>
            <button type="button" className="modal-close" disabled={imageUrlDialog.busy} onClick={() => setImageUrlDialog(null)} aria-label="关闭图片链接对话框"><X size={18} /></button>
            <h3>通过链接插入图片</h3>
            <label><span>图片 URL</span><input autoFocus value={imageUrlDialog.url} onChange={(event) => setImageUrlDialog({ ...imageUrlDialog, url: event.target.value, error: '' })} placeholder="https://... 或 /本地资源路径" /></label>
            <label><span>替代文字</span><input value={imageUrlDialog.alt} onChange={(event) => setImageUrlDialog({ ...imageUrlDialog, alt: event.target.value })} placeholder="用于检索和无障碍阅读" /></label>
            {imageUrlDialog.error && <p className="doi-fetch-error" role="alert">{imageUrlDialog.error}</p>}
            <div className="modal-actions">
              <button type="button" className="btn-ghost" disabled={imageUrlDialog.busy} onClick={() => setImageUrlDialog(null)}>取消</button>
              <button type="button" className="btn-primary" disabled={imageUrlDialog.busy || !imageUrlDialog.url.trim()} onClick={insertImageFromUrl}>{imageUrlDialog.busy ? '加载中…' : '插入图片'}</button>
            </div>
          </section>
        </div>,
        document.body
      )}
      {annotationEditor && createPortal(
        <div className="image-preview-overlay" onMouseDown={() => setAnnotationEditor(null)} role="dialog" aria-modal="true" aria-label="图片标注编辑器">
          <div className="image-annotation-panel" onMouseDown={(event) => event.stopPropagation()}>
            <button type="button" className="modal-close" onClick={() => setAnnotationEditor(null)} aria-label="关闭图片标注"><X size={18} /></button>
            <h3>图片标注</h3>
            <div className="image-preview-toolbar image-annotation-toolbar">
              <button type="button" onClick={() => setAnnotationEditor({ ...annotationEditor, zoom: Math.max(0.5, annotationEditor.zoom - 0.25) })} aria-label="缩小标注图片"><ZoomOut size={17} /></button>
              <button type="button" onClick={() => setAnnotationEditor({ ...annotationEditor, zoom: 1 })}>重置 {Math.round(annotationEditor.zoom * 100)}%</button>
              <button type="button" onClick={() => setAnnotationEditor({ ...annotationEditor, zoom: Math.min(3, annotationEditor.zoom + 0.25) })} aria-label="放大标注图片"><ZoomIn size={17} /></button>
              <button type="button" onClick={() => saveImageFile(annotationEditor)}><Download size={17} />保存原图</button>
            </div>
            <div className="image-annotation-stage">
              <div className="image-annotation-canvas" style={{ width: `${annotationEditor.zoom * 100}%` }}>
                <img src={annotationEditor.src} alt={annotationEditor.alt} />
                <span
                  className="image-annotation-marker"
                  style={{
                    left: `${annotationEditor.x / annotationEditor.canvasWidth * 100}%`,
                    top: `${annotationEditor.y / annotationEditor.canvasHeight * 100}%`,
                    color: annotationEditor.color,
                    borderColor: annotationEditor.color,
                  }}
                >{annotationEditor.text || '标注位置'}</span>
              </div>
            </div>
            <div className="annotation-form">
              <input value={annotationEditor.text} onChange={(event) => setAnnotationEditor({ ...annotationEditor, text: event.target.value })} placeholder="标注文字" />
              <input type="color" value={annotationEditor.color} onChange={(event) => setAnnotationEditor({ ...annotationEditor, color: event.target.value })} title="标注颜色" />
              <label>X<input type="range" min="8" max={Math.max(8, annotationEditor.canvasWidth - 8)} value={annotationEditor.x} onChange={(event) => setAnnotationEditor({ ...annotationEditor, x: Number(event.target.value) })} /></label>
              <label>Y<input type="range" min="24" max={Math.max(24, annotationEditor.canvasHeight - 8)} value={annotationEditor.y} onChange={(event) => setAnnotationEditor({ ...annotationEditor, y: Number(event.target.value) })} /></label>
              <button type="button" className="btn-primary" disabled={!annotationEditor.text.trim()} onClick={saveAnnotation}>保存标注</button>
            </div>
            {imageToolError && <p className="doi-fetch-error" role="alert">{imageToolError}</p>}
          </div>
        </div>,
        document.body
      )}
      {previewImage && createPortal(
        <div className="image-preview-overlay" onMouseDown={() => setPreviewImage(null)} role="dialog" aria-modal="true" aria-label="图片预览">
          <figure className="image-preview-dialog" onMouseDown={(event) => event.stopPropagation()}>
            <div className="image-preview-toolbar">
              <button type="button" onClick={() => setPreviewImage({ ...previewImage, zoom: Math.max(0.25, (previewImage.zoom || 1) - 0.25) })} aria-label="缩小预览图片"><ZoomOut size={18} /></button>
              <button type="button" onClick={() => setPreviewImage({ ...previewImage, zoom: 1 })}>重置 {Math.round((previewImage.zoom || 1) * 100)}%</button>
              <button type="button" onClick={() => setPreviewImage({ ...previewImage, zoom: Math.min(4, (previewImage.zoom || 1) + 0.25) })} aria-label="放大预览图片"><ZoomIn size={18} /></button>
              <button type="button" onClick={() => saveImageFile(previewImage)}><Download size={18} />保存图片</button>
              <button type="button" onClick={() => setPreviewImage(null)} aria-label="关闭图片预览"><X size={18} /></button>
            </div>
            <div className="image-preview-stage"><img style={{ width: `${(previewImage.zoom || 1) * 100}%`, maxWidth: 'none', maxHeight: 'none' }} src={previewImage.src} alt={previewImage.alt || '科研图片'} /></div>
            <figcaption>{previewImage.alt || previewImage.title || '科研图片'}</figcaption>
            {imageToolError && <p className="doi-fetch-error" role="alert">{imageToolError}</p>}
          </figure>
        </div>,
        document.body
      )}
    </div>
  );
}
