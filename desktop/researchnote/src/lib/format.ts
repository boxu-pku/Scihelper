export function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

export function tagsFromText(value: string) {
  return value
    .split(/[,\s，、]+/)
    .map((item) => item.trim().replace(/^#/, ''))
    .filter(Boolean);
}

export function tagsToText(tags: string[]) {
  return tags.map((tag) => `#${tag}`).join(' ');
}

export function diaryTemplate(date: string) {
  return `# ${date} 科研日记

## 今日目标

- 

## 今日完成

- 

## 关键进展

- 

## 遇到的问题

- 

## 重要想法

- 

## 实验 / 代码 / 数据记录

- 

## 明日计划

- 
`;
}

function escapeHtml(value: string) {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

export function renderMarkdown(markdown: string) {
  const lines = escapeHtml(markdown).split('\n');
  let inList = false;
  const html: string[] = [];
  for (const line of lines) {
    const image = line.match(/^!\[(.*)]\((.*)\)$/);
    if (image) {
      if (inList) {
        html.push('</ul>');
        inList = false;
      }
      html.push(`<figure><img src="${image[2]}" alt="${image[1]}" /></figure>`);
      continue;
    }
    if (line.startsWith('### ')) {
      if (inList) {
        html.push('</ul>');
        inList = false;
      }
      html.push(`<h3>${line.slice(4)}</h3>`);
      continue;
    }
    if (line.startsWith('## ')) {
      if (inList) {
        html.push('</ul>');
        inList = false;
      }
      html.push(`<h2>${line.slice(3)}</h2>`);
      continue;
    }
    if (line.startsWith('# ')) {
      if (inList) {
        html.push('</ul>');
        inList = false;
      }
      html.push(`<h1>${line.slice(2)}</h1>`);
      continue;
    }
    if (line.startsWith('- ')) {
      if (!inList) {
        html.push('<ul>');
        inList = true;
      }
      html.push(`<li>${inlineMarkdown(line.slice(2))}</li>`);
      continue;
    }
    if (inList) {
      html.push('</ul>');
      inList = false;
    }
    html.push(line.trim() ? `<p>${inlineMarkdown(line)}</p>` : '<br />');
  }
  if (inList) html.push('</ul>');
  return html.join('');
}

function inlineMarkdown(value: string) {
  return value
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/==(.*?)==/g, '<mark>$1</mark>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

